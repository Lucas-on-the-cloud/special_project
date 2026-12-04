from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time

import numpy as np
import torch
import yaml

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[2]
BASE = REPO / 'experiments' / 'EXP-002-WGN' / 'reproduction' / 'code'
sys.path.insert(0, str(BASE / 'src'))

FREQUENCY_CODE = REPO / 'experiments' / 'EXP-006-DCT-WGN' / 'code'
sys.path.append(str(FREQUENCY_CODE))
LATE_FREQUENCY_METHODS = ('dct_band_energy', 'local_energy_control')
EARLY_FREQUENCY_METHODS = ('early_dct_band_energy', 'early_local_energy_control')
EARLY_DCT_DEGRADATION = 'early_dct_degradation'
FREQUENCY_BRANCH_METHODS = (*LATE_FREQUENCY_METHODS, *EARLY_FREQUENCY_METHODS, EARLY_DCT_DEGRADATION)
DEGRADATION_METHODS = ('degradation_control', 'degradation_consistency', EARLY_DCT_DEGRADATION)


def seed_all(seed):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    torch.backends.cudnn.benchmark = False


def _replace_with_retry(source, destination, attempts=20):
    """Tolerate short-lived Windows reader/antivirus locks on status files."""
    for attempt in range(attempts):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt + 1 == attempts:
                raise
            time.sleep(min(0.01 * (attempt + 1), 0.25))


def atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False), encoding='utf-8')
    _replace_with_retry(temporary, path)


def atomic_save(path, payload):
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    torch.save(payload, temporary)
    _replace_with_retry(temporary, path)


def sha256(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def config_load(path):
    return yaml.safe_load(Path(path).read_text(encoding='utf-8'))


def make_model(config, pretrained=None):
    from models import GradientWGN
    from wgn.model import WaveletGuidedNetwork
    setting = config['model']
    method = config['method']
    options = {
        'pretrained': setting['pretrained'] if pretrained is None else pretrained,
        'backbone_name': setting['backbone'],
        'gate_hidden_dim': setting['gate_hidden_dim'],
    }
    if method in FREQUENCY_BRANCH_METHODS:
        from frequency_wgn import FrequencyBranchWGN
        uses_early_stage = method in EARLY_FREQUENCY_METHODS or method == EARLY_DCT_DEGRADATION
        energy_stage = setting['energy_stage'] if uses_early_stage else None
        return FrequencyBranchWGN(
            use_dct=method in ('dct_band_energy', 'early_dct_band_energy', EARLY_DCT_DEGRADATION),
            energy_stage=energy_stage,
            **options,
        )
    cls = GradientWGN if method == 'gradient' else WaveletGuidedNetwork
    return cls(**options)
