"""CPU inference for the published multilingual MiniLM ONNX export."""

import json
from pathlib import Path

import numpy as np


class MiniLMOnnx:
    def __init__(self, model_path: str) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        export = Path(model_path)
        root = export.parent.parent
        limits = json.loads((root / "sentence_bert_config.json").read_text(encoding="utf-8"))
        self._tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        pad_id = self._tokenizer.token_to_id("<pad>")
        if pad_id is None:
            raise ValueError("The MiniLM tokenizer is missing its padding token")
        self._tokenizer.enable_truncation(max_length=int(limits["max_seq_length"]))
        self._tokenizer.enable_padding(pad_id=pad_id, pad_token="<pad>")

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self._session = ort.InferenceSession(str(export), sess_options=options, providers=["CPUExecutionProvider"])
        self._input_names = {value.name for value in self._session.get_inputs()}
        if not {"input_ids", "attention_mask"} <= self._input_names <= {
            "input_ids", "attention_mask", "token_type_ids"
        }:
            raise ValueError("Unexpected inputs in the MiniLM ONNX model")
        if "last_hidden_state" not in {value.name for value in self._session.get_outputs()}:
            raise ValueError("The MiniLM ONNX model must export token embeddings")

    def encode(self, texts: list[str], *, normalize_embeddings: bool, batch_size: int, show_progress_bar: bool):
        vectors = []
        for offset in range(0, len(texts), batch_size):
            tokens = self._tokenizer.encode_batch([text.strip() for text in texts[offset:offset + batch_size]])
            mask = np.asarray([row.attention_mask for row in tokens], dtype=np.int64)
            inputs = {"input_ids": np.asarray([row.ids for row in tokens], dtype=np.int64), "attention_mask": mask}
            if "token_type_ids" in self._input_names:
                inputs["token_type_ids"] = np.asarray([row.type_ids for row in tokens], dtype=np.int64)
            hidden = self._session.run(["last_hidden_state"], inputs)[0]
            weights = mask.astype(np.float32)[..., None]
            pooled = (hidden * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
            if normalize_embeddings:
                pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            vectors.append(pooled)
        return np.concatenate(vectors)
