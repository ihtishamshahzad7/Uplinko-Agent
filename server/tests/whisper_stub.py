"""A speech model with the real file format but without training, so that the real Faster-Whisper, CTranslate2, tokenizer and voice detection run.
It understands nothing: its words are noise, and the library takes it for an English model. It proves that a recording goes through the whole library, not that speech is recognised."""
import json
from pathlib import Path

import numpy as np


def build(folder: Path) -> Path:
    from ctranslate2.specs import whisper_spec
    from tokenizers import AddedToken, Tokenizer, decoders, models, pre_tokenizers
    folder.mkdir(parents=True, exist_ok=True)
    alphabet = sorted(pre_tokenizers.ByteLevel.alphabet())
    langs = ["en", "zh", "de", "es", "ru", "ko", "fr", "ja", "pt", "tr", "pl", "ca", "nl", "ar", "sv", "it", "id", "hi", "fi", "vi", "he", "uk", "el", "ms", "cs", "ro", "da", "hu", "ta", "no", "th", "ur"]
    special = ["<|endoftext|>", "<|startoftranscript|>", *(f"<|{x}|>" for x in langs), "<|translate|>", "<|transcribe|>", "<|startoflm|>", "<|startofprev|>", "<|nospeech|>", "<|notimestamps|>"]
    times = [f"<|{i * 0.02:.2f}|>" for i in range(1501)]
    fill_up = [f"unused{n}" for n in range(50257 - len(alphabet))]
    special += [f"<|unused{n}|>" for n in range(51865 - 50257 - len(special) - len(times))]  # the library tells a multilingual model by its size and by these positions
    t = Tokenizer(models.BPE(vocab={c: n for n, c in enumerate(alphabet + fill_up)}, merges=[]))
    t.pre_tokenizer, t.decoder = pre_tokenizers.ByteLevel(add_prefix_space=False), decoders.ByteLevel()
    t.add_special_tokens([AddedToken(x, special=True, normalized=False) for x in special])
    t.add_tokens([AddedToken(x, normalized=False) for x in times])
    t.save(str(folder / "tokenizer.json"))
    size, dim, heads, mels = t.get_vocab_size(), 16, 2, 80
    rng = np.random.default_rng(1)

    def r(*shape):
        return rng.normal(0, 0.05, shape).astype(np.float32)
    spec = whisper_spec.WhisperSpec(1, heads, 1, heads)

    def norm(n):
        n.gamma, n.beta = np.ones(dim, np.float32), np.zeros(dim, np.float32)

    def linear(x, o, i):
        x.weight, x.bias = r(o, i), np.zeros(o, np.float32)
    e, d = spec.encoder, spec.decoder
    e.conv1.weight, e.conv1.bias = r(dim, mels, 3), np.zeros(dim, np.float32)
    e.conv2.weight, e.conv2.bias = r(dim, dim, 3), np.zeros(dim, np.float32)
    e.position_encodings.encodings = r(1500, dim)
    norm(e.layer_norm)
    d.embeddings.weight = r(size, dim)
    d.position_encodings.encodings = r(448, dim)
    d.scale_embeddings = False
    norm(d.layer_norm)
    d.projection.weight = d.embeddings.weight
    for layers, cross in ((e.layer, False), (d.layer, True)):
        for x in layers:
            for a, both in ((x.self_attention, True), *(((x.attention, False),) if cross else ())):
                norm(a.layer_norm)
                linear(a.linear[0], dim * (3 if both else 1), dim)
                if not both:
                    linear(a.linear[1], dim * 2, dim)
                linear(a.linear[-1], dim, dim)
            norm(x.ffn.layer_norm)
            linear(x.ffn.linear_0, dim * 4, dim)
            linear(x.ffn.linear_1, dim, dim * 4)
    vocab = t.get_vocab()
    spec.register_vocabulary([w for w, _ in sorted(vocab.items(), key=lambda p: p[1])])
    spec.config.suppress_ids, spec.config.suppress_ids_begin = [], []
    spec.config.lang_ids = [vocab[f"<|{x}|>"] for x in langs]
    spec.config.alignment_heads = [[0, 0]]
    spec.validate()
    spec.save(str(folder))
    (folder / "preprocessor_config.json").write_text(json.dumps({"feature_size": mels, "sampling_rate": 16000, "hop_length": 160, "chunk_length": 30, "n_fft": 400}))
    return folder
