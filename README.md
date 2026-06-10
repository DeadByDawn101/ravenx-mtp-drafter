# RavenX MTP Drafter ⚡🐦‍⬛ — Multi-Token Prediction for Any Model

**Model-agnostic Multi-Token Prediction (MTP) drafter for speculative decoding on Apple Silicon.**

> Architecture extracted from Google's hidden Gemma 4 MTP heads (stripped from public release, recovered from LiteRT by [SeatownSin](https://huggingface.co/SeatownSin/gemma-4-E4B-mtp-drafter)). Extended to be model-agnostic and MLX-native.

## What Is This?

Google trained ALL Gemma 4 models with MTP heads for built-in speculative decoding, then **deliberately stripped them** from the public HuggingFace release. The community extracted the hidden weights from LiteRT format.

**We go further:** make the MTP drafter architecture model-agnostic and trainable on Apple Silicon via MLX, so you can build custom speculative decoding heads for ANY model.

## Why MTP Matters

```
STANDARD INFERENCE:
  Generate 1 token → verify → generate 1 token → verify → ...
  Speed: ~18 tok/s on Gemma 4 12B

WITH MTP DRAFTER:
  Draft N tokens (cheap, 78M params) → verify all N at once (1 forward pass)
  Speed: ~30-50 tok/s (1.5-3x speedup!)

THE KEY:
  80% top-5 overlap between drafter and base model
  Tree-based verification: check multiple candidates per position
  Production engines (vLLM/SGLang): fused verification = real speedup
```

## Google's Hidden MTP Architecture (Extracted)

```
78M parameter lightweight transformer (4 layers):

Input: concat(token_embedding, projected_activation) [5120]
  → Linear pre-projection [5120 → 256]
  → 4 transformer blocks:
      Blocks 0-2: sliding attention (window=512), head_dim=256, 4Q/2KV heads
      Block 3:    full attention, head_dim=512, 4Q/2KV heads
  → RMSNorm → parallel heads:
      LM head:   [256 → vocab_size] with tanh soft-cap at 30.0
      Post-proj:  [256 → 2560] (recurrent: fed back as next step)
```

### Critical Architecture Details

| Detail | Value | Why It Matters |
|--------|-------|----------------|
| Q-only attention | Drafter has no K/V projections | Attends over base model's shared KV banks |
| No 1/sqrt(d) scaling | QK-norm with scale=1.0 | Adding standard scaling BREAKS it (80% → 20% accuracy) |
| Heterogeneous heads | Blocks 0-2: dim=256, Block 3: dim=512 | Often misidentified as "8 heads" |
| BF16 required | FP16 causes degeneration after ~50 tokens | Unscaled attention is precision-sensitive |
| 35% step-0 acceptance | From dequantized INT4/INT8 | Full BF16 training would reach ~80%+ |

## Model-Agnostic Training (NEW)

Train a custom MTP drafter for ANY model:

```python
from ravenx_mtp import MTPDrafter, MTPTrainer

# Train drafter for Gemma 4 12B
trainer = MTPTrainer(
    base_model="OBLITERATUS/Gemma-4-12B-OBLITERATED",
    drafter_config={
        "hidden_dim": 256,
        "num_layers": 4,
        "num_heads": 4,
        "intermediate_dim": 2048,
        "activation": "geglu",
    },
    framework="mlx",  # or "pytorch"
)

# Train on base model's activations
trainer.train(
    data_path="data/train.jsonl",
    epochs=3,
    lr=1e-4,
    output_path="drafters/gemma4-12b-drafter",
)

# Use for speculative decoding
drafter = MTPDrafter.load("drafters/gemma4-12b-drafter")
# 1.5-3x inference speedup!
```

## Connection to RavenX Stack

```
OpenMirai (inference engine)
  └── MTP Drafter (THIS REPO — speculative decoding)
      └── Trained on base model activations
      └── 78M params vs 12B base = 150x cheaper per token
      └── Draft N tokens → verify in one pass

GRAM (multi-trajectory)
  └── Generate N reasoning trajectories
  └── MTP drafter accelerates EACH trajectory
  └── Combined: faster AND better reasoning

OpenMythos (depth extrapolation)  
  └── More depth loops = more tokens generated
  └── MTP drafter speeds up each loop
  └── Combined: deeper reasoning without slowdown
```

## Upstream Sources

| Source | What We Took |
|--------|-------------|
| [SeatownSin/gemma-4-E4B-mtp-drafter](https://huggingface.co/SeatownSin/gemma-4-E4B-mtp-drafter) | Extracted MTP architecture, weights, benchmarks |
| [shadowlilac extraction effort](https://huggingface.co/shadowlilac/gemma-4-e4b-mtp-extraction-effort) | Community reverse engineering |
| [Google LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM) | C++ runner showing drafter interface |

## Contributors

Built by [**@DeadByDawn101**](https://github.com/DeadByDawn101) / **RavenX LLC**

- **Gabe Garcia** — Security TPM, 8+ years Apple, Google AI certified
- **Claude (Anthropic)** — AI pair programmer

## License

MIT (code) + Gemma License (derived weights)

> *"We don't give up. We do what others don't and build what isn't possible."* — RavenX LLC
