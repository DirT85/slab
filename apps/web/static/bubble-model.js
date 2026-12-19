// Graph rows are token accounts. The standalone bubble endpoint already groups
// by owner. In both cases keep unresolved accounts and non-holder funders off the map.
const total = rows => rows.some(r => r.pct == null) ? null : rows.reduce((n, r) => n + Number(r.pct), 0);

export function holderMap(data) {
  const accounts = new Map();
  for (const row of data.holders || []) {
    if (!row.owner || row.owner === data.mint || Number(row.amount) === 0) continue;
    if (!accounts.has(row.owner)) accounts.set(row.owner, []);
    accounts.get(row.owner).push(row);
  }
  const funding = (data.edges || []).filter(e => e.kind === "funded" && e.source && e.target &&
    e.source !== e.target && e.source !== data.mint && e.target !== data.mint);
  const incoming = new Map(funding.map(e => [e.target, e]));
  const wallets = Array.from(accounts, ([id, rows]) => {
    const first = incoming.get(id);
    const previous = first && incoming.get(first.source);
    const path = [previous, first].filter(Boolean);
    return {id, pct:total(rows), amount:rows.reduce((n, r) => n + Number(r.amount), 0), path};
  });
  wallets.sort((a,b) => b.amount - a.amount || b.pct - a.pct || a.id.localeCompare(b.id));

  // A common source connects its recipients even when the source holds no tokens.
  // Only actual holder-to-holder funding transfers become visible lines.
  const related = new Map();
  function connect(key, members) {
    if (!related.has(key)) related.set(key, new Set());
    for (const id of members) related.get(key).add(id);
  }
  wallets.forEach((w, i) => {
    w.rank = i + 1;
    connect(w.id, [w.id]);
    for (const edge of w.path) connect(edge.source, [w.id]);
  });
  for (const group of data.clusters || []) {
    connect(group, (group.holders || group.wallets || []).filter(id => accounts.has(id)));
  }
  const components = new Map(wallets.map(w => [w.id, new Set([w])]));
  for (const ids of related.values()) {
    const combined = new Set();
    for (const id of ids) for (const wallet of components.get(id)) combined.add(wallet);
    for (const w of combined) components.set(w.id, combined);
  }
  const clusters = Array.from(new Set(components.values()))
    .filter(set => set.size > 1)
    .map(set => {
      const members = [...set].sort((a,b) => a.rank - b.rank);
      return {members, pct:total(members)};
    })
    .sort((a,b) => b.pct - a.pct || a.members[0].rank - b.members[0].rank);
  clusters.forEach((group, i) => {
    group.name = "Cluster " + String.fromCharCode(65+i);
    group.color = ["#21e6b2","#ad85ff","#ffb656","#37caff","#ff7999"][i] || `hsl(${(i*137)%360} 80% 68%)`;
    for (const w of group.members) w.cluster = group;
  });
  const links = funding.filter(e => accounts.has(e.source) && accounts.has(e.target));
  return {wallets, clusters, links};
}

function bounds(circles) {
  const left = Math.min(...circles.map(c => c.x - c.r));
  const right = Math.max(...circles.map(c => c.x + c.r));
  const top = Math.min(...circles.map(c => c.y - c.r));
  const bottom = Math.max(...circles.map(c => c.y + c.r));
  return {x:(left+right)/2, y:(top+bottom)/2, width:right-left, height:bottom-top};
}

// Sample tangencies in a fixed order. Prefer the closest free spot to the
// center, with a golden-angle offset to break ties without a running simulation.
function place(placed, r, gap, aspect) {
  if (!placed.length) return {x:0, y:0, r};
  let best, score = Infinity;
  for (const near of placed) {
    for (let step = 0; step < 48; step++) {
      const angle = placed.length * 2.399963 + step * Math.PI / 24;
      const x = near.x + (near.r + gap + r) * Math.cos(angle);
      const y = near.y + (near.r + gap + r) * Math.sin(angle);
      const cost = (x/aspect)**2 + y*y;
      if (cost >= score || placed.some(c => (c.x-x)**2 + (c.y-y)**2 < (r+c.r+gap-0.001)**2)) continue;
      best = {x,y,r};
      score = cost;
    }
  }
  return best;
}

export function pack({wallets, clusters}, width, height) {
  const aspect = width / height;
  const peak = wallets[0].pct || 1;
  const radius = w => Math.sqrt(10**2 + 37**2 * (w.pct || 0) / peak);
  const occupied = [], circles = [];
  for (const group of clusters) {
    const local = [];
    for (const w of group.members) local.push({...place(local, radius(w), 4, 1), id:w.id});
    const center = bounds(local);
    const r = Math.max(...local.map(c => Math.hypot(c.x-center.x, c.y-center.y)+c.r));
    const spot = place(occupied, r, 7, aspect);
    occupied.push(spot);
    for (const c of local) circles.push({...c, x:c.x-center.x+spot.x, y:c.y-center.y+spot.y});
  }
  // Reserve the cluster envelopes so isolated holders sit outside the groups.
  for (const w of wallets) {
    if (w.cluster) continue;
    const c = {...place(occupied, radius(w), 14, aspect), id:w.id};
    occupied.push(c);
    circles.push(c);
  }
  const box = bounds(circles);
  const scale = Math.min((width-30)/box.width, (height-30)/box.height, 1.85);
  return new Map(circles.map(c => [c.id, {
    x:width/2 + (c.x-box.x)*scale, y:height/2 + (c.y-box.y)*scale, r:c.r*scale
  }]));
}
