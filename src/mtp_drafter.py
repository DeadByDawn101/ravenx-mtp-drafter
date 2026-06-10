"""MTP Drafter — Model-agnostic Multi-Token Prediction head.

Architecture extracted from Google's hidden Gemma 4 MTP heads.
Made model-agnostic for training custom drafters on ANY base model.

Key insight: A 78M drafter can predict the next token with 80% top-5
overlap with a 12B base model. Draft N → verify in 1 pass = 1.5-3x speedup.

Author: RavenX LLC / @DeadByDawn101
Reference: SeatownSin/gemma-4-E4B-mtp-drafter (HuggingFace)
"""
import math
from dataclasses import dataclass
from typing import Optional

try:
    import mlx.core as mx
    import mlx.nn as nn
    HAS_MLX = True
except ImportError:
    HAS_MLX = False

try:
    import torch
    import torch.nn as torch_nn
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False


@dataclass
class MTPConfig:
    """Configuration for MTP drafter."""
    hidden_dim: int = 256
    num_layers: int = 4
    num_heads: int = 4
    num_kv_heads: int = 2
    intermediate_dim: int = 2048
    vocab_size: int = 262144
    input_dim: int = 5120  # concat(embedding, activation)
    output_proj_dim: int = 2560  # Recurrent projection
    sliding_window: int = 512
    soft_cap: float = 30.0
    use_qk_norm: bool = True
    attention_scale: float = 1.0  # NO 1/sqrt(d) — critical!
    activation: str = "geglu"
    
    # Per-layer head dimensions (heterogeneous like Gemma 4)
    head_dims: Optional[list] = None  # [256, 256, 256, 512]
    
    def __post_init__(self):
        if self.head_dims is None:
            # Default: Gemma 4 pattern
            self.head_dims = [self.hidden_dim] * (self.num_layers - 1) + [self.hidden_dim * 2]


if HAS_MLX:
    class MLXMTPDrafter(nn.Module):
        """MLX implementation of MTP drafter for Apple Silicon."""
        
        def __init__(self, config: MTPConfig):
            super().__init__()
            self.config = config
            
            # Pre-projection: input_dim → hidden_dim
            self.pre_proj = nn.Linear(config.input_dim, config.hidden_dim, bias=False)
            
            # Transformer blocks
            self.blocks = [MLXDrafterBlock(config, i) for i in range(config.num_layers)]
            
            # Output heads
            self.norm = nn.RMSNorm(config.hidden_dim)
            self.lm_head = nn.Linear(config.hidden_dim, config.vocab_size, bias=False)
            self.post_proj = nn.Linear(config.hidden_dim, config.output_proj_dim, bias=False)
            
            self.soft_cap = config.soft_cap
        
        def __call__(self, token_embedding, activation, base_kv_cache=None):
            # Concat embedding + activation
            x = mx.concatenate([token_embedding, activation], axis=-1)
            x = self.pre_proj(x)
            
            for block in self.blocks:
                x = block(x, base_kv_cache)
            
            x = self.norm(x)
            
            # LM head with soft-cap
            logits = self.lm_head(x)
            logits = self.soft_cap * mx.tanh(logits / self.soft_cap)
            
            # Recurrent projection
            next_activation = self.post_proj(x)
            
            return logits, next_activation
    
    class MLXDrafterBlock(nn.Module):
        def __init__(self, config: MTPConfig, layer_idx: int):
            super().__init__()
            self.norm = nn.RMSNorm(config.hidden_dim)
            head_dim = config.head_dims[layer_idx]
            
            # Q-only attention (K/V come from base model)
            self.q_proj = nn.Linear(config.hidden_dim, config.num_heads * head_dim, bias=False)
            
            if config.use_qk_norm:
                self.q_norm = nn.RMSNorm(head_dim)
            
            self.o_proj = nn.Linear(config.num_heads * head_dim, config.hidden_dim, bias=False)
            
            # GeGLU MLP
            self.mlp_norm = nn.RMSNorm(config.hidden_dim)
            self.gate_proj = nn.Linear(config.hidden_dim, config.intermediate_dim, bias=False)
            self.up_proj = nn.Linear(config.hidden_dim, config.intermediate_dim, bias=False)
            self.down_proj = nn.Linear(config.intermediate_dim, config.hidden_dim, bias=False)
            
            self.is_sliding = layer_idx < config.num_layers - 1
            self.head_dim = head_dim
            self.num_heads = config.num_heads
            self.scale = config.attention_scale
        
        def __call__(self, x, base_kv_cache=None):
            h = self.norm(x)
            
            # Q-only attention
            q = self.q_proj(h)
            B, T, _ = q.shape
            q = q.reshape(B, T, self.num_heads, self.head_dim).transpose(0, 2, 1, 3)
            
            if hasattr(self, 'q_norm'):
                q = self.q_norm(q)
            
            # K/V from base model cache (placeholder)
            if base_kv_cache is not None:
                k, v = base_kv_cache
            else:
                k = q  # Self-attention fallback for training
                v = q
            
            # Attention with scale=1.0 (NO 1/sqrt(d))
            scores = (q @ k.transpose(0, 1, 3, 2)) * self.scale
            
            if self.is_sliding:
                # Apply sliding window mask
                pass
            
            attn = mx.softmax(scores, axis=-1)
            out = (attn @ v).transpose(0, 2, 1, 3).reshape(B, T, -1)
            x = x + self.o_proj(out)
            
            # GeGLU MLP
            h = self.mlp_norm(x)
            x = x + self.down_proj(nn.gelu(self.gate_proj(h)) * self.up_proj(h))
            
            return x


# Training data for model-level MTP knowledge
TRAINING_EXAMPLES = [
    {
        "messages": [
            {"role": "system", "content": "You are a deep reasoning agent with multi-token prediction capabilities."},
            {"role": "user", "content": "What is Multi-Token Prediction (MTP) and how does it speed up inference?"},
            {"role": "assistant", "content": "Multi-Token Prediction (MTP) uses a lightweight drafter (78M params) to predict the next N tokens cheaply, then verifies all N in a single forward pass of the base model (12B params).\n\nThe key numbers:\n- 78M drafter vs 12B base = 150x cheaper per draft token\n- 80% top-5 overlap between drafter and base predictions\n- 35% step-0 acceptance from INT4 weights, ~80%+ from BF16\n- 1.5-3x inference speedup in production engines\n\nArchitecture: 4-layer transformer with Q-only attention (no K/V projections — attends over base model's shared KV banks). Uses QK-norm with scale=1.0 (NOT 1/sqrt(d) — adding standard scaling breaks accuracy). GeGLU activation. Recurrent design: output projection feeds back as next step's input.\n\nCritical: BF16 required. FP16 causes degeneration after ~50 tokens due to overflow in unscaled dot products."},
        ]
    },
    {
        "messages": [
            {"role": "system", "content": "You are a deep reasoning agent with multi-token prediction capabilities."},
            {"role": "user", "content": "Explain the Q-only attention mechanism in MTP drafters."},
            {"role": "assistant", "content": "Q-only attention is the key architectural innovation in MTP drafters:\n\n**Standard attention:** Each layer owns Q, K, V projections. Generates its own KV cache.\n\n**Q-only attention:** The drafter ONLY has Q projections. K and V come from the BASE model's KV cache (specifically from layers 22 and 23 in Gemma 4).\n\nWhy this works:\n1. The base model has already computed rich KV representations during prefill\n2. The drafter's Q projections learn to query these representations\n3. No duplicate KV computation = much cheaper inference\n4. Blocks 0-2 attend to sliding window KV (layer 22), Block 3 attends to full attention KV (layer 23)\n\nCritical detail: attention_scale = 1.0, NOT 1/sqrt(d_head). Gemma 4 uses QK-norm instead of traditional scaling. Adding 1/sqrt(d) drops top-5 accuracy from 80% to 20%."},
        ]
    },
]
