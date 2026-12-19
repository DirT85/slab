import { esc } from "./chain-ui.js?v=1221a";
const palette = ["#f59e0b", "#10b981", "#ec4899", "#06b6d4", "#f97316", "#a78bfa"];
const evidenceLink = (e) => e && (e.kind === "tx" || e.kind === "account") ?
  `https://solscan.io/${e.kind === "tx" ? "tx" : "account"}/${encodeURIComponent(e.ref)}` : "";

// Each trace has its own canvas, node selection and animation.
export function fundingGraph(root, answer, signal) {
  const canvas = root.querySelector("canvas");
  const details = root.querySelector("aside");
  let positions = [], frame = 0;
  function color(node) {
    if (node.kind === "mint") return "#8b5cf6";
    if (node.cluster) return palette[(Number(node.cluster.split("-")[1]) - 1) % palette.length];
    return node.kind === "holder" ? "#3b82f6" : "#aab1c2";
  }
  function hash(text) { let x = 2166136261; for (const c of text) x = Math.imul(x ^ c.charCodeAt(0), 16777619); return x >>> 0; }
  function layout(nodes, edges) {
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const byId = new Map(nodes.map((n, i) => [n.id, i]));
    positions = nodes.map((n, i) => {
      const angle = (hash(n.id) % 6283) / 1000;
      const radius = n.kind === "mint" ? 0 : 70 + (hash(n.id + "r") % Math.max(80, Math.min(w, h) / 3));
      return { x: w / 2 + Math.cos(angle) * radius, y: h / 2 + Math.sin(angle) * radius, vx: 0, vy: 0, node: n };
    });
    if (positions.length) positions[0].x = w / 2, positions[0].y = h / 2;
    const links = edges.map((e) => [byId.get(e.source), byId.get(e.target), e]).filter((e) => e[0] != null && e[1] != null);
    cancelAnimationFrame(frame);
    let ticks = 0;
    function animate() {
      const force = positions.map(() => ({ x: 0, y: 0 }));
      for (let i = 0; i < positions.length; i++) for (let j = i + 1; j < positions.length; j++) {
        const dx = positions[j].x - positions[i].x, dy = positions[j].y - positions[i].y;
        const distance = Math.max(20, Math.hypot(dx, dy)), push = 1200 / (distance * distance);
        force[i].x -= dx / distance * push; force[i].y -= dy / distance * push;
        force[j].x += dx / distance * push; force[j].y += dy / distance * push;
      }
      for (const [i, j, edge] of links) {
        const dx = positions[j].x - positions[i].x, dy = positions[j].y - positions[i].y;
        const distance = Math.max(1, Math.hypot(dx, dy));
        const pull = (distance - (edge.kind === "holds" ? 135 : 95)) * 0.005;
        force[i].x += dx / distance * pull; force[i].y += dy / distance * pull;
        force[j].x -= dx / distance * pull; force[j].y -= dy / distance * pull;
      }
      for (let i = 1; i < positions.length; i++) {
        const p = positions[i];
        p.vx = (p.vx + force[i].x) * .86; p.vy = (p.vy + force[i].y) * .86;
        p.x = Math.max(25, Math.min(w - 25, p.x + p.vx));
        p.y = Math.max(25, Math.min(h - 25, p.y + p.vy));
      }
      draw(links);
      if (++ticks < 180) frame = requestAnimationFrame(animate);
    }
    animate();
  }
  function draw(links) {
    const dpr = devicePixelRatio || 1;
    canvas.width = Math.max(1, canvas.clientWidth * dpr); canvas.height = Math.max(1, canvas.clientHeight * dpr);
    const ctx = canvas.getContext("2d"); ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
    for (const [i, j, e] of links) {
      ctx.beginPath(); ctx.moveTo(positions[i].x, positions[i].y); ctx.lineTo(positions[j].x, positions[j].y);
      ctx.strokeStyle = e.kind === "holds" ? "#4b3a70" : "#365968"; ctx.lineWidth = e.kind === "holds" ? 1.5 : 2;
      ctx.stroke();
    }
    for (const p of positions) {
      ctx.beginPath(); ctx.arc(p.x, p.y, p.node.kind === "mint" ? 12 : 9, 0, Math.PI * 2);
      ctx.fillStyle = color(p.node); ctx.fill();
      ctx.fillStyle = "#d7dbe8"; ctx.font = "11px system-ui"; ctx.textAlign = "center";
      ctx.fillText(p.node.label, p.x, p.y - 15);
    }
  }
  function showNode(node) {
    const edges = answer.data.edges.filter((e) => e.source === node.id || e.target === node.id);
    details.innerHTML = `<h3>${esc(node.kind)} ${esc(node.cluster || "")}</h3>
      <p><a href="https://solscan.io/account/${encodeURIComponent(node.id)}" target="_blank" rel="noopener">${esc(node.id)} ↗</a></p>
      <ul>${node.facts.map((fact) => `<li>${esc(fact)}</li>`).join("")}</ul>
      <h3>Edges and evidence</h3><ul>${edges.map((e) => {
        const other = e.source === node.id ? e.target : e.source;
        const detail = e.kind === "holds" ? `${Number(e.pct).toFixed(2)}% of supply` :
          e.kind === "received" ? `${esc(e.amount)} tokens${e.pct == null ? "" : ` (${Number(e.pct).toFixed(4)}% of current supply)`}` : `${esc(e.sol)} SOL`;
        return `<li>${esc(e.kind)} · ${esc(other)} · ${detail} · <a href="${evidenceLink(e.evidence)}" target="_blank" rel="noopener">${esc(e.evidence?.ref)} ↗</a></li>`;
      }).join("")}</ul>`;
  }
  canvas.addEventListener("click", (event) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - rect.left, y = event.clientY - rect.top;
    const nearest = positions.find((p) => Math.hypot(p.x - x, p.y - y) < 18);
    if (nearest) showNode(nearest.node);
  });

  const observer = new ResizeObserver(() => {
    cancelAnimationFrame(frame);
    if (canvas.clientWidth) layout(answer.data.nodes, answer.data.edges);
  });
  observer.observe(canvas);
  const stop = () => {
    observer.disconnect();
    cancelAnimationFrame(frame);
  };
  signal.addEventListener("abort", stop, {once:true});
  return stop;
}
