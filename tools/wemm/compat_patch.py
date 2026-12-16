"""补上 transformers 5.19 已经删掉、但 WeMM 的 BERT 还在用的老 API。

报错：`'BertModel' object has no attribute 'invert_attention_mask'`
（transformers 5.x 把 ModuleUtilsMixin.invert_attention_mask 移除了，
 官方 README 锁的是 transformers 5.2.0）
"""

from __future__ import annotations

import sys

import torch


def _invert_attention_mask(self, encoder_attention_mask):
    """transformers 4.x ModuleUtilsMixin 的原实现。"""
    if encoder_attention_mask.dim() == 3:
        mask = encoder_attention_mask[:, None, :, :]
    else:
        mask = encoder_attention_mask[:, None, None, :]
    if mask.dtype == torch.bool:
        mask = (~mask) * torch.finfo(self.dtype).min
    else:
        mask = (1.0 - mask) * torch.finfo(self.dtype).min
    return mask


def apply() -> list[str]:
    patched = []
    for name, module in list(sys.modules.items()):
        if not name.endswith(".h5_modeling_bert") or module is None:
            continue
        cls = getattr(module, "BertModel", None)
        if cls is not None and not hasattr(cls, "invert_attention_mask"):
            cls.invert_attention_mask = _invert_attention_mask
            patched.append(name)
    if patched:
        print("[compat] invert_attention_mask -> " + ", ".join(patched), flush=True)
    else:
        print("[compat] 无需 patch（或模块尚未加载）", flush=True)
    return patched