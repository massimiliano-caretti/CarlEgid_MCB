"""
TripoSR (Tripo AI & Stability AI, MIT: LICENSE beside this file; github.com/VAST-AI-Research/TripoSR at 107cefd),
the minimal part CarlEgid needs to turn one photograph into a density field: the same modules under the same names, so
the published model.ckpt loads strictly, with what CarlEgid never uses left out (OmegaConf, the Hugging Face download,
diffusers' attention processors, rendering, rembg, texture baking, torchmcubes).

  image tokenizer   DINO ViT-B/16 (transformers' ViTModel, its config.json read from disk; the weights are in
                    model.ckpt): the photo's patch features
  tokenizer         3 learnt planes of 32 x 32 x 1024 tokens
  backbone          16 transformer blocks (self-attention, cross-attention to the photo, GEGLU feed-forward)
  post processor    each plane upsampled to 64 x 64 x 40 (a transposed convolution)
  decoder           a 9-layer SiLU MLP: density and colour of any point read off the three planes
  density_grid      the density on a res^3 grid in [-radius, radius]^3 (chunks of points: the VRAM stays small)

Runs in the "carlegid_media" environment only (engine/sandbox/helpers/triposr_mesh.py); the engine never imports it.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import torch
import torch.nn.functional as F
from torch import nn


class Attention(nn.Module):
    """diffusers' Attention as TripoSR configures it: no bias on q / k / v, an output projection, scaled dot product."""

    def __init__(self, query_dim: int, heads: int, dim_head: int, cross_attention_dim: int | None = None):
        super().__init__()
        inner = heads * dim_head
        self.heads = heads
        self.to_q = nn.Linear(query_dim, inner, bias=False)
        self.to_k = nn.Linear(cross_attention_dim or query_dim, inner, bias=False)
        self.to_v = nn.Linear(cross_attention_dim or query_dim, inner, bias=False)
        self.to_out = nn.ModuleList([nn.Linear(inner, query_dim), nn.Dropout(0.0)])

    def forward(self, hidden: torch.Tensor, context: torch.Tensor | None = None) -> torch.Tensor:
        context = hidden if context is None else context
        batch = hidden.shape[0]

        def heads(x: torch.Tensor) -> torch.Tensor:
            return x.view(batch, -1, self.heads, x.shape[-1] // self.heads).transpose(1, 2)

        out = F.scaled_dot_product_attention(heads(self.to_q(hidden)), heads(self.to_k(context)),
                                             heads(self.to_v(context)))
        out = out.transpose(1, 2).reshape(batch, -1, out.shape[1] * out.shape[3]).to(hidden.dtype)
        return self.to_out[0](out)


class GEGLU(nn.Module):
    def __init__(self, dim_in: int, dim_out: int):
        super().__init__()
        self.proj = nn.Linear(dim_in, dim_out * 2)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x, gate = self.proj(x).chunk(2, dim=-1)
        return x * F.gelu(gate)


class FeedForward(nn.Module):
    def __init__(self, dim: int, mult: int = 4):
        super().__init__()
        self.net = nn.ModuleList([GEGLU(dim, dim * mult), nn.Dropout(0.0), nn.Linear(dim * mult, dim)])

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        for module in self.net:
            x = module(x)
        return x


class BasicTransformerBlock(nn.Module):
    def __init__(self, dim: int, heads: int, dim_head: int, cross_attention_dim: int):
        super().__init__()
        self.norm1 = nn.LayerNorm(dim)
        self.attn1 = Attention(dim, heads, dim_head)
        self.norm2 = nn.LayerNorm(dim)
        self.attn2 = Attention(dim, heads, dim_head, cross_attention_dim)
        self.norm3 = nn.LayerNorm(dim)
        self.ff = FeedForward(dim)

    def forward(self, x: torch.Tensor, context: torch.Tensor) -> torch.Tensor:
        x = self.attn1(self.norm1(x)) + x
        x = self.attn2(self.norm2(x), context) + x
        return self.ff(self.norm3(x)) + x


class Transformer1D(nn.Module):
    def __init__(self, in_channels: int, heads: int, dim_head: int, layers: int, cross_attention_dim: int):
        super().__init__()
        inner = heads * dim_head
        self.norm = nn.GroupNorm(32, in_channels, eps=1e-6, affine=True)
        self.proj_in = nn.Linear(in_channels, inner)
        self.transformer_blocks = nn.ModuleList(
            [BasicTransformerBlock(inner, heads, dim_head, cross_attention_dim) for _ in range(layers)])
        self.proj_out = nn.Linear(inner, in_channels)

    def forward(self, tokens: torch.Tensor, context: torch.Tensor) -> torch.Tensor:
        batch, channels, length = tokens.shape
        x = self.proj_in(self.norm(tokens).permute(0, 2, 1))
        for block in self.transformer_blocks:
            x = block(x, context)
        return self.proj_out(x).permute(0, 2, 1).contiguous() + tokens


class DINOSingleImageTokenizer(nn.Module):
    def __init__(self, vit_config: Path):
        super().__init__()
        from transformers import ViTConfig, ViTModel

        config = ViTConfig.from_dict(json.loads(Path(vit_config).read_text(encoding="utf-8")))
        self.model = ViTModel(config)
        self.register_buffer("image_mean", torch.as_tensor([0.485, 0.456, 0.406]).reshape(1, 3, 1, 1),
                             persistent=False)
        self.register_buffer("image_std", torch.as_tensor([0.229, 0.224, 0.225]).reshape(1, 3, 1, 1),
                             persistent=False)

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        """(B, 3, H, W) in 0-1 -> the patch features (B, tokens, 768)."""
        out = self.model((images - self.image_mean) / self.image_std, interpolate_pos_encoding=True)
        return out.last_hidden_state


class Triplane1DTokenizer(nn.Module):
    def __init__(self, plane_size: int, num_channels: int):
        super().__init__()
        self.plane_size = plane_size
        self.embeddings = nn.Parameter(torch.randn(3, num_channels, plane_size, plane_size) / math.sqrt(num_channels))

    def forward(self, batch: int) -> torch.Tensor:
        planes, channels = self.embeddings.shape[:2]
        return self.embeddings.unsqueeze(0).expand(batch, -1, -1, -1, -1).permute(0, 2, 1, 3, 4).reshape(
            batch, channels, planes * self.plane_size * self.plane_size)

    def detokenize(self, tokens: torch.Tensor) -> torch.Tensor:
        batch, channels, _ = tokens.shape
        return tokens.reshape(batch, channels, 3, self.plane_size, self.plane_size).permute(0, 2, 1, 3, 4)


class TriplaneUpsampleNetwork(nn.Module):
    def __init__(self, in_channels: int, out_channels: int):
        super().__init__()
        self.upsample = nn.ConvTranspose2d(in_channels, out_channels, kernel_size=2, stride=2)

    def forward(self, planes: torch.Tensor) -> torch.Tensor:
        batch, count = planes.shape[:2]
        up = self.upsample(planes.reshape(batch * count, *planes.shape[2:]))
        return up.reshape(batch, count, *up.shape[1:])


class NeRFMLP(nn.Module):
    def __init__(self, in_channels: int, neurons: int, hidden_layers: int):
        super().__init__()
        layers: list[nn.Module] = [nn.Linear(in_channels, neurons), nn.SiLU(inplace=True)]
        for _ in range(hidden_layers - 1):
            layers += [nn.Linear(neurons, neurons), nn.SiLU(inplace=True)]
        layers.append(nn.Linear(neurons, 4))                       # density + 3 colour features
        self.layers = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.layers(x)


class TSR(nn.Module):
    """config: TripoSR's config.yaml read as a dict (the values of the published model)."""

    def __init__(self, config: dict, vit_config: Path):
        super().__init__()
        tokenizer, backbone, post, decoder = (config["tokenizer"], config["backbone"], config["post_processor"],
                                              config["decoder"])
        self.cond_image_size = int(config["cond_image_size"])
        self.radius = float(config["renderer"]["radius"])
        self.density_bias = float(config["renderer"].get("density_bias", -1.0))
        self.image_tokenizer = DINOSingleImageTokenizer(vit_config)
        self.tokenizer = Triplane1DTokenizer(int(tokenizer["plane_size"]), int(tokenizer["num_channels"]))
        self.backbone = Transformer1D(int(tokenizer["num_channels"]), int(backbone["num_attention_heads"]),
                                      int(backbone["attention_head_dim"]), int(backbone["num_layers"]),
                                      int(backbone["cross_attention_dim"]))
        self.post_processor = TriplaneUpsampleNetwork(int(post["in_channels"]), int(post["out_channels"]))
        self.decoder = NeRFMLP(int(decoder["in_channels"]), int(decoder["n_neurons"]),
                               int(decoder["n_hidden_layers"]))

    @torch.no_grad()
    def forward(self, image: torch.Tensor) -> torch.Tensor:
        """image (H, W, 3) in 0-1 -> the scene code: 3 planes (3, 40, 64, 64)."""
        x = F.interpolate(image.permute(2, 0, 1)[None], (self.cond_image_size, self.cond_image_size),
                          mode="bilinear", align_corners=False, antialias=True)
        context = self.image_tokenizer(x)
        tokens = self.backbone(self.tokenizer(1), context)
        return self.post_processor(self.tokenizer.detokenize(tokens))[0]

    @torch.no_grad()
    def query(self, planes: torch.Tensor, points: torch.Tensor, chunk: int = 65536) -> tuple[torch.Tensor, torch.Tensor]:
        """Density (after exp, the model's activation) and colour (0-1) at points in [-radius, radius]^3."""
        densities, colours = [], []
        for start in range(0, points.shape[0], chunk):
            x = points[start:start + chunk] / self.radius               # to [-1, 1]
            pairs = torch.stack((x[:, [0, 1]], x[:, [0, 2]], x[:, [1, 2]]), dim=0)[:, None]   # (3, 1, N, 2)
            features = F.grid_sample(planes, pairs, align_corners=False, mode="bilinear")     # (3, C, 1, N)
            out = self.decoder(features[:, :, 0].permute(2, 0, 1).reshape(x.shape[0], -1))
            densities.append(torch.exp(out[:, 0] + self.density_bias))
            colours.append(torch.sigmoid(out[:, 1:4]))
        return torch.cat(densities), torch.cat(colours)

    def density_grid(self, planes: torch.Tensor, resolution: int, chunk: int = 65536) -> torch.Tensor:
        """The density on a resolution^3 grid over [-radius, radius]^3, indexed [x, y, z] (on the CPU)."""
        axis = torch.linspace(-self.radius, self.radius, resolution, device=planes.device)
        grid = torch.empty(resolution, resolution, resolution)
        for i in range(resolution):                                     # one x slice at a time
            y, z = torch.meshgrid(axis, axis, indexing="ij")
            points = torch.stack((torch.full_like(y, float(axis[i])), y, z), dim=-1).reshape(-1, 3)
            grid[i] = self.query(planes, points, chunk)[0].reshape(resolution, resolution).cpu()
        return grid


# transformers 5 names the ViT layers differently from the checkpoint (written with transformers 4): old -> new, applied
# only when the model built here uses the new names
VIT_RENAMES = ((".encoder.layer.", ".layers."), (".attention.attention.query.", ".attention.q_proj."),
               (".attention.attention.key.", ".attention.k_proj."),
               (".attention.attention.value.", ".attention.v_proj."),
               (".attention.output.dense.", ".attention.o_proj."), (".intermediate.dense.", ".mlp.fc1."),
               (".output.dense.", ".mlp.fc2."))


def vit_names(state: dict, expected) -> dict:
    """The checkpoint's DINO keys renamed to the installed transformers' names when they differ (VIT_RENAMES)."""
    if any(".encoder.layer." in key for key in expected) or not any(".layers." in key for key in expected):
        return state
    renamed = {}
    for key, value in state.items():
        if key.startswith("image_tokenizer.model.encoder.layer."):
            for old, new in VIT_RENAMES:
                key = key.replace(old, new)
        renamed[key] = value
    return renamed


def load(folder: Path, device: str) -> TSR:
    """The model of `folder` (config.yaml, model.ckpt, dino-vitb16/config.json), loaded strictly, in eval mode."""
    import yaml

    folder = Path(folder)
    config = yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8"))
    model = TSR(config, folder / "dino-vitb16" / "config.json")
    state = torch.load(folder / "model.ckpt", map_location="cpu", weights_only=True)
    model.load_state_dict(vit_names(state, model.state_dict().keys()), strict=True)
    return model.to(device).eval()
