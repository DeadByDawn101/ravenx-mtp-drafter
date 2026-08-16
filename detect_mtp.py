import json, os

model_path = "PocketAiHub/Qwen3.8-27B-Abliterated-MLX-4bit"
adapter_path = os.path.expanduser("~/Developer/iq-injection/adapters-iq-v2")

from mlx_lm import load
model, tok = load(model_path, adapter_path=adapter_path)

args = vars(model.args)
tc = args.get("text_config", {})
if not isinstance(tc, dict):
    tc = vars(tc)

print("="*60)
print("  MTP DETECTION SCAN")
print("="*60)

mtp_keys = ["mtp_num_hidden_layers", "num_draft_layers", "speculative_heads", "medusa_num_heads"]
found = []
for k in mtp_keys:
    if k in tc:
        print(f"  CONFIG HIT: {k} = {tc[k]}")
        found.append(k)

if not found:
    print("  CONFIG: No MTP keys found")

print()
weight_hits = []

def scan(obj, prefix=""):
    for k in (obj.keys() if hasattr(obj, "keys") else []):
        full = f"{prefix}.{k}" if prefix else str(k)
        if "mtp" in str(k).lower():
            weight_hits.append(full)
            print(f"  WEIGHT HIT: {full}")
        v = obj[k] if hasattr(obj, "__getitem__") else getattr(obj, k, None)
        if hasattr(v, "keys"):
            scan(v, full)

scan(model)

if not weight_hits:
    print("  WEIGHTS: No MTP tensors found")

print()
print("="*60)
if found and weight_hits:
    print("  RESULT: NATIVE MTP — ACTIVATE (no drafter needed)")
elif found and not weight_hits:
    print("  RESULT: MTP CONFIG BUT WEIGHTS STRIPPED — INJECT ESI")
else:
    print("  RESULT: NO MTP — INJECT ESI DRAFTER")
print(f"  Config hits: {len(found)}")
print(f"  Weight hits: {len(weight_hits)}")
print(f"  Hidden: {tc.get('hidden_size', '?')}")
print(f"  Vocab: {tc.get('vocab_size', '?')}")
print(f"  ESI drafter input_dim: {tc.get('hidden_size', 0) * 2}")
print("="*60)
