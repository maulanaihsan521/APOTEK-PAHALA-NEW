"""Evaluasi ekspor resmi CatBoost per bulan, tanpa DLL x64 dan tanpa pelatihan."""
import importlib
import numpy as np


class FixedModel:
    def __init__(self, year):
        self.module = importlib.import_module(f"app.core.model{year}")
        self.model = m = self.module.catboost_model
        # CatBoost membandingkan fitur numerik dalam presisi float32.
        m.float_feature_borders = [np.asarray(x, dtype=np.float32).tolist()
                                   for x in m.float_feature_borders]
        self.leaves = np.asarray(m.leaf_values, dtype=float).ravel()

    def predict(self, df, thread_count=1):
        mod = self.module
        values = df.iloc[:, 3:].to_numpy(dtype=np.float32).tolist()
        categories = df.iloc[:, :3].values.tolist()
        binary = np.array([mod.bins(row, cats) for row, cats in zip(values, categories)],
                          dtype=np.int32).T
        m = self.model
        result = np.zeros(len(df))
        split = offset = 0
        for depth in m.tree_depth:
            index = np.zeros(len(df), dtype=np.int32)
            for level in range(depth):
                value = binary[m.tree_split_feature_index[split]] ^ m.tree_split_xor_mask[split]
                index |= (value >= m.tree_split_border[split]).astype(np.int32) << level
                split += 1
            result += self.leaves[offset + index]
            offset += 1 << depth
        return result * m.scale + m.biases[0]
