import test from "node:test";
import assert from "node:assert/strict";
import { holderMap, pack } from "../apps/web/static/bubble-model.js";

const hold = (owner, pct) => ({owner, amount:String(pct * 1000), pct});
const fund = (source, target) => ({kind:"funded", source, target, evidence:{ref:source + target}});

test("combine balances per wallet and exclude the mint, unresolved accounts and non-holder funders", () => {
  const model = holderMap({
    mint:"mint",
    holders:[hold("a", 3), hold(null, 5), hold("b", 7), hold("a", 5), hold("mint", 20), hold("c", 0)],
    edges:[{kind:"holds", source:"mint", target:"a"}, fund("source","a"), fund("source","b")]
  });
  assert.deepEqual(model.wallets.map(w => [w.rank, w.id, w.pct]), [[1,"a",8], [2,"b",7]]);
  assert.equal(model.clusters[0].pct, 15);
  assert.equal(model.links.length, 0);
});

test("retain two-hop evidence, sort clusters by supply and draw only direct funding links", () => {
  const model = holderMap({
    holders:["a","b","c","d","e","f"].map((id,i) => hold(id,i+1)),
    edges:[fund("a","b"), fund("parent","x"), fund("parent","y"), fund("x","d"), fund("y","e"),
      {kind:"holds", source:"d", target:"c"}]
  });
  assert.deepEqual(model.clusters.map(g => [g.name, g.pct]), [["Cluster A",9],["Cluster B",3]]);
  assert.deepEqual(model.wallets.find(w => w.id === "d").path.map(e => e.evidence.ref), ["parentx","xd"]);
  assert.deepEqual(model.links, [fund("a","b")]);
  assert.equal(model.wallets.filter(w => !w.cluster).length, 2);
});

test("both endpoint cluster formats work and missing percentages stay unknown", () => {
  const model = holderMap({
    holders:[hold("a",2), {owner:"b", amount:"3000", pct:null}, hold("c",5), hold("d",7)],
    clusters:[{wallets:["a","b"]}, {holders:["d","c"]}]
  });
  assert.deepEqual(model.clusters.map(g => g.pct), [12,null]);
});

test("packing is deterministic, in bounds and overlap-free for mobile and desktop", () => {
  const holders = Array.from({length:25}, (_,i) => hold("wallet"+i, 8/(1+i)));
  const edges = holders.slice(0,12).map((h,i) => fund("source"+(i%3), h.owner));
  for (const [width,height] of [[358,320],[830,454]]) {
    for (const links of [edges, []]) {
      const model = holderMap({holders,edges:links});
      const layout = pack(model,width,height);
      assert.deepEqual(layout, pack(holderMap({holders:holders.toReversed(),edges:links}),width,height));
      assert.equal(layout.size,25);
      for (const a of layout.values()) {
        assert.ok(a.x >= a.r && a.y >= a.r && a.x+a.r <= width && a.y+a.r <= height);
        for (const b of layout.values()) {
          if (a !== b) assert.ok(Math.hypot(a.x-b.x, a.y-b.y) >= a.r+b.r);
        }
      }
    }
  }
});
