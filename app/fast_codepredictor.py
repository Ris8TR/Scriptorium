"""Faster code predictor loop for Qwen3-TTS (qwen_tts 0.1.x).

For every audio frame (12 per second of audio) the talker asks the small
code predictor for the 15 remaining codebook tokens. qwen_tts does this by
calling Hugging Face ``generate()``, which rebuilds logits processors,
stopping criteria, cache and validation on every call: on a fast GPU the
work is dominated by that Python overhead, not by the GPU.

This module replaces that call with a plain decode loop that does the same
math (same embeddings, same lm_head per step, same temperature / top-k /
top-p sampling), so the output is equivalent while the CPU cost per frame
drops a lot. Enable with ``patch()``; disable with ALEXANDRIA_FAST_CP=0.
"""
import os

import torch

_PATCHED = False


def _sample(logits, do_sample, top_k, top_p, temperature):
    """HF-equivalent sampling: temperature -> top-k -> top-p -> multinomial."""
    if not do_sample:
        return logits.argmax(dim=-1)
    logits = logits.float()
    if temperature is not None and temperature > 0 and temperature != 1.0:
        logits = logits / temperature
    if top_k is not None and 0 < top_k < logits.shape[-1]:
        kth = torch.topk(logits, top_k, dim=-1).values[..., -1:]
        logits = logits.masked_fill(logits < kth, float("-inf"))
    if top_p is not None and top_p < 1.0:
        sorted_logits, sorted_idx = torch.sort(logits, descending=True, dim=-1)
        cum = sorted_logits.softmax(dim=-1).cumsum(dim=-1)
        remove = cum > top_p
        remove[..., 1:] = remove[..., :-1].clone()
        remove[..., 0] = False
        logits = logits.masked_fill(remove.scatter(-1, sorted_idx, remove), float("-inf"))
    probs = logits.softmax(dim=-1)
    return torch.multinomial(probs, num_samples=1).squeeze(-1)


class _Result:
    __slots__ = ("sequences",)

    def __init__(self, sequences):
        self.sequences = sequences


@torch.no_grad()
def fast_generate(cp, inputs_embeds, max_new_tokens, do_sample=True, top_p=1.0,
                  top_k=50, temperature=0.9, **_ignored):
    """Drop-in for code_predictor.generate(...) returning .sequences [B, N]."""
    from transformers.cache_utils import DynamicCache

    model = cp.model
    cache = DynamicCache()
    bsz, plen, _ = inputs_embeds.shape
    device = inputs_embeds.device

    # Prefill (hidden state + first codebook embedding)
    pos = torch.arange(plen, device=device)
    out = model(
        inputs_embeds=cp.small_to_mtp_projection(inputs_embeds),
        past_key_values=cache,
        use_cache=True,
        cache_position=pos,
        position_ids=pos.unsqueeze(0).expand(bsz, -1),
    )
    hidden = out.last_hidden_state[:, -1]
    step = plen - 2
    tokens = []
    embeds = model.get_input_embeddings()
    cur = plen
    for _ in range(max_new_tokens):
        tok = _sample(cp.lm_head[step](hidden), do_sample, top_k, top_p, temperature)
        tokens.append(tok)
        if len(tokens) == max_new_tokens:
            break
        step += 1
        emb = embeds[step - 1](tok.unsqueeze(1))
        pos = torch.tensor([cur], device=device)
        out = model(
            inputs_embeds=cp.small_to_mtp_projection(emb),
            past_key_values=cache,
            use_cache=True,
            cache_position=pos,
            position_ids=pos.unsqueeze(0).expand(bsz, -1),
        )
        hidden = out.last_hidden_state[:, -1]
        cur += 1
    return _Result(torch.stack(tokens, dim=1))


class _GraphRunner:
    """The whole code predictor generation (prefill + all decode steps +
    sampling) for one batch size, recorded once as a CUDA graph and then
    replayed with a single launch per audio frame.

    Same math as the stock model: same layers and weights, causal attention
    over a static KV buffer, same per-step embeddings and lm_heads. Sampling
    uses the Gumbel-max trick on the temperature-scaled, top-k-filtered
    logits, which draws from exactly the same distribution as softmax +
    multinomial but can live inside a CUDA graph.
    """

    def __init__(self, cp, inputs_embeds, n_new, do_sample, top_k, temperature, pool):
        from qwen_tts.core.models import modeling_qwen3_tts as m

        self.cp = cp
        self.model = cp.model
        self.n_new = n_new
        self.do_sample = do_sample
        self.top_k = top_k
        self.temperature = temperature
        self._rope = m.apply_rotary_pos_emb

        bsz, plen, dim = inputs_embeds.shape
        dev, dtype = inputs_embeds.device, inputs_embeds.dtype
        cfg = self.model.config
        self.head_dim = getattr(cfg, "head_dim", None) or cfg.hidden_size // cfg.num_attention_heads
        self.groups = cfg.num_attention_heads // cfg.num_key_value_heads
        max_len = plen + n_new - 1

        self.static_in = torch.zeros(bsz, plen, dim, device=dev, dtype=dtype)
        self.static_out = torch.zeros(bsz, n_new, device=dev, dtype=torch.long)
        self.kb = [torch.zeros(bsz, cfg.num_key_value_heads, max_len, self.head_dim, device=dev, dtype=dtype)
                   for _ in self.model.layers]
        self.vb = [torch.zeros_like(k) for k in self.kb]
        pos = torch.arange(max_len, device=dev).unsqueeze(0)
        self.cos, self.sin = self.model.rotary_emb(self.static_in, pos)

        self.static_in.copy_(inputs_embeds)
        side = torch.cuda.Stream()
        side.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(side):
            for _ in range(2):
                self._run()
        torch.cuda.current_stream().wait_stream(side)
        self.graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph, pool=pool):
            self._run()

    def _layers(self, x, start):
        bsz, t, _ = x.shape
        end = start + t
        cos, sin = self.cos[:, start:end], self.sin[:, start:end]
        for li, layer in enumerate(self.model.layers):
            at = layer.self_attn
            res = x
            h = layer.input_layernorm(x)
            shape = (bsz, t, -1, self.head_dim)
            q = at.q_norm(at.q_proj(h).view(shape)).transpose(1, 2)
            k = at.k_norm(at.k_proj(h).view(shape)).transpose(1, 2)
            v = at.v_proj(h).view(shape).transpose(1, 2)
            q, k = self._rope(q, k, cos, sin)
            self.kb[li][:, :, start:end].copy_(k)
            self.vb[li][:, :, start:end].copy_(v)
            kk = self.kb[li][:, :, :end]
            vv = self.vb[li][:, :, :end]
            if self.groups > 1:
                kk = kk.repeat_interleave(self.groups, dim=1)
                vv = vv.repeat_interleave(self.groups, dim=1)
            o = torch.nn.functional.scaled_dot_product_attention(
                q, kk, vv, is_causal=t > 1, scale=at.scaling)
            x = res + at.o_proj(o.transpose(1, 2).reshape(bsz, t, -1))
            x = x + layer.mlp(layer.post_attention_layernorm(x))
        return self.model.norm(x)

    def _pick(self, logits):
        logits = logits.float()
        if not self.do_sample:
            return logits.argmax(dim=-1)
        if self.temperature and self.temperature != 1.0:
            logits = logits / self.temperature
        if self.top_k and 0 < self.top_k < logits.shape[-1]:
            kth = torch.topk(logits, self.top_k, dim=-1).values[..., -1:]
            logits = logits.masked_fill(logits < kth, float("-inf"))
        u = torch.rand_like(logits).clamp_(min=1e-20, max=1.0 - 1e-7)
        return (logits - torch.log(-torch.log(u))).argmax(dim=-1)

    def _run(self):
        cp = self.cp
        embeds = self.model.get_input_embeddings()
        plen = self.static_in.shape[1]
        h = self._layers(cp.small_to_mtp_projection(self.static_in), 0)
        step = plen - 2
        cur = plen
        for i in range(self.n_new):
            tok = self._pick(cp.lm_head[step](h[:, -1]))
            self.static_out[:, i].copy_(tok)
            if i == self.n_new - 1:
                break
            step += 1
            emb = embeds[step - 1](tok.unsqueeze(1))
            h = self._layers(cp.small_to_mtp_projection(emb), cur)
            cur += 1

    def __call__(self, inputs_embeds):
        self.static_in.copy_(inputs_embeds)
        self.graph.replay()
        return self.static_out.clone()


_graphs = {}
_graph_lock = None
_graph_pool = None
_graph_disabled = os.environ.get("ALEXANDRIA_CP_GRAPH", "1") == "0"


@torch.no_grad()
def graph_generate(cp, inputs_embeds, max_new_tokens, do_sample=True, top_p=1.0,
                   top_k=50, temperature=0.9):
    """CUDA-graph version of the code predictor; falls back to fast_generate."""
    global _graph_lock, _graph_pool, _graph_disabled
    if (_graph_disabled or not inputs_embeds.is_cuda or (top_p is not None and top_p < 1.0)
            or inputs_embeds.shape[1] != 2):
        return fast_generate(cp, inputs_embeds, max_new_tokens, do_sample=do_sample,
                             top_p=top_p, top_k=top_k, temperature=temperature)
    import threading
    if _graph_lock is None:
        _graph_lock = threading.Lock()
    key = (id(cp), inputs_embeds.shape[0], inputs_embeds.dtype, inputs_embeds.device,
           max_new_tokens, bool(do_sample), top_k, temperature)
    with _graph_lock:
        runner = _graphs.get(key)
        if runner is None:
            try:
                # Each graph gets its own private memory pool: graphs of
                # different batch sizes are replayed in arbitrary order, and
                # PyTorch only guarantees a shared pool when replay order
                # matches capture order.
                torch.cuda.synchronize()
                runner = _GraphRunner(cp, inputs_embeds, max_new_tokens, bool(do_sample),
                                      top_k, temperature, torch.cuda.graph_pool_handle())
                torch.cuda.synchronize()
                _graphs[key] = runner
                print(f"[fast_cp] CUDA graph ready for batch size {inputs_embeds.shape[0]}")
            except Exception as e:
                _graph_disabled = True
                print(f"[fast_cp] CUDA graph unavailable, using the plain fast loop: {e}")
                return fast_generate(cp, inputs_embeds, max_new_tokens, do_sample=do_sample,
                                     top_p=top_p, top_k=top_k, temperature=temperature)
        return _Result(runner(inputs_embeds))


def _patch_codec_decode():
    """Decode the audio of a batch one item at a time.

    qwen_tts decodes the codes of the whole batch in one call. That step is
    quick, but its memory grows with batch size x audio length: measured
    +2.3 GB for 4 short lines and +5.8 GB for 10 (the generation itself adds
    under 1 GB). On a 16 GB card that pushes the driver into system-RAM
    fallback and the whole run slows down ~8x. Decoding item by item gives
    the same audio with a peak of a single item.
    """
    try:
        from qwen_tts.inference.qwen3_tts_tokenizer import Qwen3TTSTokenizer
    except Exception as e:
        print(f"[fast_cp] codec decode patch not applied: {e}")
        return
    if getattr(Qwen3TTSTokenizer.decode, "_alexandria_per_item", False):
        return
    orig = Qwen3TTSTokenizer.decode

    def decode(self, encoded):
        if isinstance(encoded, list) and len(encoded) > 1:
            wavs, sr = [], None
            for item in encoded:
                w, sr = orig(self, [item])
                wavs.extend(w)
            return wavs, sr
        return orig(self, encoded)

    decode._alexandria_per_item = True
    Qwen3TTSTokenizer.decode = decode


def _patch_eos_hold():
    """Stop the talker from ending a line too early.

    Qwen3-TTS often emits its end token while it is still on the last
    syllable: the line ends abruptly or with almost no tail (median 50 ms of
    silence, 11% cut mid-word on a 64-line test). Here the end token stays
    forbidden until the model has wanted it (p > 0.2) on N frames. Same test:
    0% abrupt endings, ~330 ms natural tail, no extra speech.
    ALEXANDRIA_EOS_HOLD=N sets the number of frames (default 3, 0 = off).
    """
    n_hold = int(os.environ.get("ALEXANDRIA_EOS_HOLD", "3") or 0)
    if n_hold <= 0:
        return
    try:
        from qwen_tts.core.models import modeling_qwen3_tts as m
        from transformers import LogitsProcessor, LogitsProcessorList
    except Exception as e:
        print(f"[fast_cp] EOS hold not applied: {e}")
        return
    talker_cls = m.Qwen3TTSTalkerForConditionalGeneration
    if getattr(talker_cls.generate, "_alexandria_eos_hold", False):
        return
    orig = talker_cls.generate

    class _EosHold(LogitsProcessor):
        def __init__(self, eos_id, n):
            self.eos_id, self.n, self.count = eos_id, n, None

        def __call__(self, input_ids, scores):
            if self.count is None or self.count.shape[0] != scores.shape[0]:
                self.count = torch.zeros(scores.shape[0], dtype=torch.long, device=scores.device)
            want = torch.softmax(scores.float(), -1)[:, self.eos_id] > 0.2
            scores[self.count < self.n, self.eos_id] = -float("inf")
            self.count += want.long()
            return scores

    def generate(self, *args, **kwargs):
        eos_id = kwargs.get("eos_token_id")
        if eos_id is None:
            eos_id = getattr(self.config, "codec_eos_token_id", None)
        if isinstance(eos_id, int) and "logits_processor" not in kwargs:
            kwargs["logits_processor"] = LogitsProcessorList([_EosHold(eos_id, n_hold)])
        return orig(self, *args, **kwargs)

    generate._alexandria_eos_hold = True
    talker_cls.generate = generate
    print(f"[fast_cp] EOS hold: end token allowed after {n_hold} frames of intent")


def patch():
    """Route every Qwen3-TTS code predictor .generate() through the fast path."""
    global _PATCHED
    _patch_eos_hold()
    if _PATCHED or os.environ.get("ALEXANDRIA_FAST_CP", "1") == "0":
        return _PATCHED
    try:
        from qwen_tts.core.models import modeling_qwen3_tts as m
    except Exception as e:  # qwen_tts missing or changed: keep stock behaviour
        print(f"[fast_cp] not applied: {e}")
        return False
    cls = m.Qwen3TTSTalkerCodePredictorModelForConditionalGeneration

    def generate(self, inputs_embeds=None, max_new_tokens=15, do_sample=True,
                 top_p=1.0, top_k=50, temperature=0.9, **kwargs):
        return graph_generate(self, inputs_embeds, max_new_tokens, do_sample=do_sample,
                              top_p=top_p, top_k=top_k, temperature=temperature)

    cls.generate = generate
    _patch_codec_decode()
    _PATCHED = True
    print("[fast_cp] Qwen3-TTS code predictor: fast path enabled (CUDA graphs when available)")
    return True
