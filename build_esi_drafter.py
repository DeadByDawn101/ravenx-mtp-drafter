import os, json, numpy as np
import mlx.core as mx
import mlx.nn as nn
from mlx_lm import load

MODEL_PATH = "PocketAiHub/Qwen3.8-27B-Abliterated-MLX-4bit"
ADAPTER_PATH = os.path.expanduser("~/Developer/iq-injection/adapters-iq-v2")

# Model structure: model['language_model']['model']['embed_tokens']
# Embed dim: 640, Hidden dim: 5120, Vocab: 248320

EMBED_DIM = 640
HIDDEN_DIM = 5120
VOCAB = 248320
DRAFTER_HIDDEN = 256
DRAFTER_LAYERS = 4
DRAFTER_HEADS = 4
DRAFTER_INTER = 2048
INPUT_DIM = EMBED_DIM * 2  # 1280 (embed + projected activation)
FP_DIM = 5

print("="*60)
print("  RavenX ESI Drafter Builder — Qwen 3.8-27B")
print("="*60)

print("\n[1] Loading model...")
model, tok = load(MODEL_PATH, adapter_path=ADAPTER_PATH)

embed = model["language_model"]["model"]["embed_tokens"]
print(f"  Embed: {embed.weight.shape}")

# Extract activations
prompts = [
    "Write a Python function to detect SQL injection",
    "Explain homomorphic encryption",
    "What is RDMA kernel bypass?",
    "Design a rate limiter",
    "Write a pentest report",
]

print(f"\n[2] Extracting embeddings from {len(prompts)} prompts...")
all_embeds = []
for i, p in enumerate(prompts):
    tokens = tok.encode(p)[:64]
    ids = mx.array([tokens])
    h = embed.weight[ids]
    all_embeds.append(np.array(h.tolist(), dtype=np.float32))
    print(f"  Prompt {i+1}: {len(tokens)} tokens, embed={h.shape}")

# Fingerprint
print(f"\n[3] Computing fingerprint...")
w = np.array(embed.weight.tolist(), dtype=np.float32).flatten()[:8192]
fp = np.array([np.mean(w), np.std(w), np.linalg.norm(w),
    np.mean(((w-np.mean(w))/(np.std(w)+1e-10))**3),
    np.mean(((w-np.mean(w))/(np.std(w)+1e-10))**4)], dtype=np.float32)
print(f"  Fingerprint: {fp}")

# Build drafter
print(f"\n[4] Building ESI drafter...")

class ESIBlock(nn.Module):
    def __init__(self):
        super().__init__()
        self.norm = nn.RMSNorm(DRAFTER_HIDDEN)
        self.q_proj = nn.Linear(DRAFTER_HIDDEN, DRAFTER_HIDDEN, bias=False)
        self.o_proj = nn.Linear(DRAFTER_HIDDEN, DRAFTER_HIDDEN, bias=False)
        self.mlp_norm = nn.RMSNorm(DRAFTER_HIDDEN)
        self.gate = nn.Linear(DRAFTER_HIDDEN, DRAFTER_INTER, bias=False)
        self.up = nn.Linear(DRAFTER_HIDDEN, DRAFTER_INTER, bias=False)
        self.down = nn.Linear(DRAFTER_INTER, DRAFTER_HIDDEN, bias=False)
    def __call__(self, x):
        h = self.norm(x)
        x = x + self.o_proj(self.q_proj(h))
        h = self.mlp_norm(x)
        x = x + self.down(nn.gelu(self.gate(h)) * self.up(h))
        return x

class ESIDrafter(nn.Module):
    def __init__(self):
        super().__init__()
        self.pre_proj = nn.Linear(INPUT_DIM, DRAFTER_HIDDEN, bias=False)
        self.fp_proj = nn.Linear(FP_DIM, DRAFTER_HIDDEN, bias=False)
        self.blocks = [ESIBlock() for _ in range(DRAFTER_LAYERS)]
        self.norm = nn.RMSNorm(DRAFTER_HIDDEN)
        self.lm_head = nn.Linear(DRAFTER_HIDDEN, VOCAB, bias=False)
        self.verify = nn.Linear(DRAFTER_HIDDEN, FP_DIM, bias=False)
    def __call__(self, embed, activation, fingerprint):
        fp_embed = self.fp_proj(fingerprint)
        x = mx.concatenate([embed, activation], axis=-1)
        x = self.pre_proj(x) + fp_embed
        for b in self.blocks:
            x = b(x)
        x = self.norm(x)
        return self.lm_head(x), self.verify(x)

drafter = ESIDrafter()
total = sum(p.size for p in drafter.parameters().values())
print(f"  Params: {total:,}")

# Test forward pass
te = mx.random.normal((1, 1, EMBED_DIM))
ta = mx.random.normal((1, 1, EMBED_DIM))
tfp = mx.array(fp.reshape(1, 1, FP_DIM))
logits, ver = drafter(te, ta, tfp)
print(f"  Logits: {logits.shape}")
print(f"  Verify: {ver.shape}")
print(f"  Forward: OK")

# Save
os.makedirs("models/esi-drafter-qwen38", exist_ok=True)
drafter.save_weights("models/esi-drafter-qwen38/weights.safetensors")
np.save("models/esi-drafter-qwen38/fingerprint.npy", fp)
with open("models/esi-drafter-qwen38/config.json", "w") as f:
    json.dump({"embed_dim": EMBED_DIM, "hidden_dim": HIDDEN_DIM,
        "drafter_hidden": DRAFTER_HIDDEN, "drafter_layers": DRAFTER_LAYERS,
        "vocab": VOCAB, "input_dim": INPUT_DIM, "fp_dim": FP_DIM,
        "total_params": total, "fingerprint": fp.tolist(),
        "base_model": "RavenX-IQ-Qwen3.8-27B",
        "esi_enabled": True}, f, indent=2)

print(f"\n{'='*60}")
print(f"  ESI DRAFTER BUILT FOR QWEN 3.8-27B")
print(f"  Params:  {total:,}")
print(f"  Input:   {INPUT_DIM} (2x{EMBED_DIM})")
print(f"  Hidden:  {DRAFTER_HIDDEN}")
print(f"  Output:  {VOCAB} logits + {FP_DIM} verify")
print(f"  ESI:     fingerprint-conditioned")
print(f"  Saved:   models/esi-drafter-qwen38/")
print(f"{'='*60}")
