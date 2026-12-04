from __future__ import annotations

import math

import torch
from torch import nn
from torch.nn import functional as F

from wgn.model import WaveletGuidedNetwork


class LocalBandEnergy(nn.Module):
    """Measure the energy distribution in overlapping 5 × 5 feature windows."""

    window_size = 5
    projection_channels = 4
    band_count = 3

    def __init__(self, in_channels: int, use_dct: bool) -> None:
        super().__init__()
        self.projection = nn.Conv2d(in_channels, self.projection_channels, 1, bias=False)
        self.use_dct = use_dct
        size = self.window_size
        indices = torch.arange(size)
        if use_dct:
            basis = (math.pi / size * indices[:, None] * (indices + 0.5)).cos()
            basis *= math.sqrt(2 / size)
            basis[0] /= math.sqrt(2)
            self.register_buffer('dct_basis', torch.kron(basis, basis), persistent=False)
            order = indices[:, None] + indices[None, :]
            bands = ((order > 0) & (order <= 2), (order >= 3) & (order <= 4), order >= 5)
        else:
            distance = (indices - size // 2).abs()
            radius = torch.maximum(distance[:, None], distance[None, :])
            bands = (radius == 0, radius == 1, radius == 2)
        masks = torch.stack(bands, dim=-1).reshape(size**2, self.band_count).float()
        self.register_buffer('band_masks', masks, persistent=False)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        projected = self.projection(features)
        batch, channels, height, width = projected.shape
        size = self.window_size
        radius = size // 2
        padded = F.pad(projected, (radius, radius, radius, radius), mode='replicate')
        patches = F.unfold(padded, kernel_size=size)
        patches = patches.reshape(batch, channels, size**2, height * width).transpose(-1, -2)
        centered = patches - patches.mean(dim=-1, keepdim=True)
        components = centered @ self.dct_basis.T if self.use_dct else centered
        energy = components.square() @ self.band_masks
        fractions = energy / energy.sum(dim=-1, keepdim=True).clamp_min(1e-6)
        return fractions.transpose(-1, -2).reshape(batch, channels * self.band_count, height, width)


class FrequencyBranchWGN(WaveletGuidedNetwork):
    """Add a local band-energy branch in parallel with the original WGSA."""

    def __init__(self, use_dct: bool, energy_stage: str | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        channels = self.backbone.num_features
        energy_channels_in = channels
        self.energy_feature_index = None
        if energy_stage is not None:
            for index, info in enumerate(self.backbone.feature_info):
                if info['module'] == energy_stage:
                    self.energy_feature_index = index
                    energy_channels_in = info['num_chs']
                    break
            if self.energy_feature_index is None:
                raise ValueError(f'Backbone has no intermediate feature named {energy_stage!r}')
        self.energy_branch = LocalBandEnergy(energy_channels_in, use_dct=use_dct)
        energy_channels = self.energy_branch.projection_channels * self.energy_branch.band_count
        self.fusion[0] = nn.Conv2d(channels * 2 + energy_channels, channels, 1, bias=False)

    def forward_features(self, images: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        if self.energy_feature_index is None:
            features = self.backbone.forward_features(images)
            band_energy = self.energy_branch(features)
        else:
            features, (early_features,) = self.backbone.forward_intermediates(
                images, indices=[self.energy_feature_index]
            )
            band_energy = F.adaptive_avg_pool2d(self.energy_branch(early_features), features.shape[-2:])
        guided, attention = self.wgsa(features)
        return self.fusion(torch.cat((features, guided, band_energy), dim=1)), attention
