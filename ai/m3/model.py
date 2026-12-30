"""Seven-point convolutions on the 121 actual sites. No rectangular padding."""
from pathlib import Path
import json
import torch
from torch import nn

TIERS = json.loads((Path(__file__).parents[1] / "model-tiers.json").read_text())
DIRECTIONS = [(2, 0), (1, 1), (-1, 1), (-2, 0), (-1, -1), (1, -1)]


def indices(topology):
    pts = [(p["x"], p["y"]) for p in topology["points"]]
    lookup = {xy: i for i, xy in enumerate(pts)}
    gather = [lookup.get((x + dx, y + dy), len(pts)) for x, y in pts
              for dx, dy in [(0, 0)] + DIRECTIONS]
    output = []
    for a in topology["actions"][:-2]:
        if a["type"] == "place":
            output.append(13 * a["to"])
        else:
            origin = a["from"]
            x, y = pts[origin]
            tx, ty = pts[a["to"] if a["type"] == "step" else a["via"]]
            d = DIRECTIONS.index((tx-x, ty-y))
            output.append(13 * origin + (1 if a["type"] == "step" else 7) + d)
    if len(set(output)) != 1279 or (topology["pass"], topology["stop"]) != (1279, 1280):
        raise RuntimeError("Action vocabulary changed")
    return torch.tensor(gather), torch.tensor(output)


class HexConv(nn.Module):
    def __init__(self, inputs, channels):
        super().__init__()
        self.mix = nn.Linear(inputs * 7, channels, bias=False)
        self.norm = nn.LayerNorm(channels)

    def forward(self, h, gather):
        b, points, c = h.shape
        padded = torch.cat([h, h.new_zeros(b, 1, c)], 1)
        neighbors = torch.index_select(padded, 1, gather)
        z = self.mix(neighbors.view(b, points, 7*c))
        return self.norm(z).to(z.dtype)


class Network(nn.Module):
    def __init__(self, topology, tier="Luna"):
        super().__init__()
        spec = TIERS[tier]
        c = spec["channels"]
        gather, output = indices(topology)
        self.register_buffer("gather", gather, persistent=False)
        self.register_buffer("output", output, persistent=False)
        self.stem = HexConv(len(topology["channels"]), c)
        self.blocks = nn.ModuleList(nn.ModuleList([HexConv(c, c), HexConv(c, c)])
                                    for _ in range(spec["blocks"]))
        # One placement, six steps and six jumps per origin. Omit off-board rays.
        self.local = nn.Linear(c, 13)
        self.owner = nn.Linear(c, 1)
        self.global_head = nn.Sequential(nn.Linear(c, c), nn.SiLU(), nn.Linear(c, 4))
        for layer in (self.local, self.global_head[-1]):
            nn.init.normal_(layer.weight, std=.008)
            nn.init.zeros_(layer.bias)

    def forward(self, x, auxiliary=True):
        h = torch.relu(self.stem(x.transpose(1, 2), self.gather))
        for a, b in self.blocks:
            h = torch.relu(h + b(torch.relu(a(h, self.gather)), self.gather))
        local = self.local(h).flatten(1).index_select(1, self.output)
        pooled = self.global_head(h.mean(dim=1))
        logits = torch.cat([local, pooled[:, :2]], dim=1).float()
        value = pooled[:, 2].float().tanh()
        if not auxiliary:
            return logits, value
        return logits, value, pooled[:, 3].float().tanh(), self.owner(h).squeeze(-1).float().tanh()
