# SPDX-License-Identifier: GPL-3.0-or-later
"""Hears and speaks, in a process of its own (voice.py starts it): a problem in there can't take the
window down, and its memory is free again when it ends. One JSON line in, one out.

Calls sherpa-onnx's C library, which works with every Python version. The shapes below are those of
c-api.h in exactly the version voice.py downloads."""

import array
import base64
import ctypes
import json
import os
import sys

KIND = {"s": ctypes.c_char_p, "i": ctypes.c_int32, "f": ctypes.c_float}


def shape(*fields):
    """fields: "name:kind", with several names of one kind split by commas; or (name, shape)."""
    rows = []
    for f in fields:
        if isinstance(f, tuple):
            rows.append(f)
        else:
            names, kind = f.split(":")
            rows += [(n, KIND[kind]) for n in names.split(",")]
    return type("Shape", (ctypes.Structure,), {"_fields_": rows})


ONE, TWO = shape("model:s"), shape("encoder,decoder:s")
EAR = shape(
    "sample_rate,feature_dim:i",
    ("model", shape(
        ("transducer", shape("encoder,decoder,joiner:s")), ("paraformer", ONE), ("nemo_ctc", ONE),
        ("whisper", shape("encoder,decoder,language,task:s", "tail,times,segments:i")), ("tdnn", ONE),
        "tokens:s", "num_threads,debug:i", "provider,model_type,modeling_unit,bpe_vocab,telespeech:s",
        ("sense_voice", shape("model,language:s", "itn:i")), ("moonshine", shape("a,b,c,d,e:s")), ("fire_red", TWO),
        ("dolphin", ONE), ("zipformer", ONE), ("canary", shape("encoder,decoder,src,tgt:s", "pnc:i")),
        ("wenet", ONE), ("omnilingual", ONE), ("medasr", ONE),
        ("funasr", shape("a,b,c,d,e,f:s", "g:i", "h,i:f", "j:i", "k:s", "l:i", "m:s")), ("fire_red_ctc", ONE),
        ("qwen", shape("a,b,c,d:s", "e,f:i", "g,h:f", "i:i", "j:s")), ("cohere", shape("a,b,c:s", "d,e:i")))),
    ("lm", shape("model:s", "scale:f")), "decoding_method:s", "max_active_paths:i", "hotwords_file:s",
    "hotwords_score:f", "rule_fsts,rule_fars:s", "blank_penalty:f", ("hr", shape("a,b,c:s")))
MOUTH = shape(
    ("vits", shape("model,lexicon,tokens,data_dir:s", "noise_scale,noise_scale_w,length_scale:f", "dict_dir:s")),
    "num_threads,debug:i", "provider:s",
    ("matcha", shape("a,b,c,d,e:s", "f,g:f", "h:s")),
    ("kokoro", shape("model,voices,tokens,data_dir:s", "length_scale:f", "dict_dir,lexicon,lang:s")),
    ("kitten", shape("a,b,c,d:s", "e:f")), ("zipvoice", shape("a,b,c,d,e,f:s", "g,h,i,j:f")),
    ("pocket", shape("a,b,c,d,e,f,g:s", "h:i")), ("supertonic", shape("a,b,c,d,e,f,g:s")),
    "rule_fsts:s", "max_num_sentences:i", "rule_fars:s", "silence_scale:f")


class Heard(ctypes.Structure):
    _fields_ = [("text", ctypes.c_char_p)]            # (more follows, which isn't needed)


class Sound(ctypes.Structure):
    _fields_ = [("samples", ctypes.POINTER(ctypes.c_float)), ("n", ctypes.c_int32), ("rate", ctypes.c_int32)]


def library(folder):
    where = os.path.join(folder, "sherpa_onnx", "lib")
    name = {"win32": "%s.dll", "darwin": "lib%s.dylib"}.get(sys.platform, "lib%s.so")
    if sys.platform != "darwin":          # (there, the second one finds the first)
        ctypes.CDLL(os.path.join(where, name % "onnxruntime"), mode=ctypes.RTLD_GLOBAL)
    lib = ctypes.CDLL(os.path.join(where, name % "sherpa-onnx-c-api"))
    p, i = ctypes.c_void_p, ctypes.c_int32
    for name, back, *takes in (
            ("CreateOfflineRecognizer", p, p), ("CreateOfflineStream", p, p), ("DestroyOfflineStream", None, p),
            ("AcceptWaveformOffline", None, p, i, p, i), ("DecodeOfflineStream", None, p, p),
            ("GetOfflineStreamResult", ctypes.POINTER(Heard), p), ("DestroyOfflineRecognizerResult", None, p),
            ("CreateOfflineTts", p, p), ("OfflineTtsGenerate", ctypes.POINTER(Sound), p, ctypes.c_char_p, i, ctypes.c_float),
            ("DestroyOfflineTtsGeneratedAudio", None, p)):
        fn = getattr(lib, "SherpaOnnx" + name)
        fn.restype, fn.argtypes = back, takes
        setattr(lib, name, fn)
    return lib


class Voice:
    def __init__(self, root, lib):
        self.root, self.lib = root, library(os.path.join(root, lib))
        self.threads = max(2, min(6, (os.cpu_count() or 4) // 2))
        self.ear, self.voices = None, {}

    def hear(self, d):
        if self.ear is None:
            file = lambda n: os.path.join(self.root, "ear", n).encode()  # noqa: E731
            c = EAR(sample_rate=16000, feature_dim=80, decoding_method=b"greedy_search", max_active_paths=4)
            c.model.transducer.encoder = file("encoder.int8.onnx")
            c.model.transducer.decoder = file("decoder.int8.onnx")
            c.model.transducer.joiner = file("joiner.int8.onnx")
            c.model.tokens, c.model.model_type = file("tokens.txt"), b"nemo_transducer"
            c.model.num_threads, c.model.provider = self.threads, b"cpu"
            self.ear = self.lib.CreateOfflineRecognizer(ctypes.byref(c))
            if not self.ear:
                raise RuntimeError("the part that hears can't be loaded")
        if not d.get("sound"):
            return {}                     # only to have it loaded
        whole = array.array("h", base64.b64decode(d["sound"]))
        sound = (ctypes.c_float * len(whole))(*(x / 32768 for x in whole))
        s = self.lib.CreateOfflineStream(self.ear)
        self.lib.AcceptWaveformOffline(s, 16000, sound, len(whole))
        self.lib.DecodeOfflineStream(self.ear, s)
        r = self.lib.GetOfflineStreamResult(s)
        text = (r.contents.text or b"").decode("utf-8", "replace").strip()
        self.lib.DestroyOfflineRecognizerResult(r)
        self.lib.DestroyOfflineStream(s)
        return {"text": text}

    def say(self, d):
        name = d["voice"]
        if name not in self.voices:
            m = os.path.join(self.root, name)
            c = MOUTH(num_threads=self.threads, provider=b"cpu", max_num_sentences=1, silence_scale=0.2)
            many = os.path.exists(f"{m}/voices.bin")
            kind = c.kokoro if many else c.vits
            kind.model = os.path.join(m, next(f for f in sorted(os.listdir(m)) if f.endswith(".onnx"))).encode()
            kind.tokens, kind.data_dir, kind.length_scale = f"{m}/tokens.txt".encode(), f"{m}/espeak-ng-data".encode(), 1
            if many:
                kind.voices = f"{m}/voices.bin".encode()
            else:
                kind.noise_scale, kind.noise_scale_w = 0.667, 0.8
            self.voices[name] = self.lib.CreateOfflineTts(ctypes.byref(c))
            if not self.voices[name]:
                del self.voices[name]
                raise RuntimeError("this voice can't be loaded")
        a = self.lib.OfflineTtsGenerate(self.voices[name], d["text"].encode(), int(d.get("speaker") or 0), 1.0)
        n, rate = a.contents.n, a.contents.rate
        if not n or not rate:
            return {"sound": "", "rate": 24000}       # nothing in it that can be said
        sound = array.array("h", (int(max(-1, min(1, x)) * 32767) for x in a.contents.samples[:n]))
        self.lib.DestroyOfflineTtsGeneratedAudio(a)
        return {"sound": base64.b64encode(sound.tobytes()).decode(), "rate": rate}


def main(root, lib):
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)                         # what the library prints isn't an answer
    voice = None
    for line in sys.stdin:
        try:
            d = json.loads(line)
            voice = voice or Voice(root, lib)
            r = {"hear": voice.hear, "say": voice.say}[d["do"]](d)
        except Exception as e:  # noqa: BLE001 — told to the window
            r = {"error": f"{type(e).__name__}: {e}"}
        out.write(json.dumps(r) + "\n")
        out.flush()


if __name__ == "__main__":
    main(*sys.argv[1:3])
