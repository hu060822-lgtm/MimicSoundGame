"""去人聲：MDX-NET 模型，在 CPU 上用 OpenVINO 跑（Intel 與 AMD 都行），裝不起來就退回 onnxruntime。"""
import sys

import numpy as np

HOP, FRAMES = 1024, 256
LENGTH = (FRAMES - 1) * HOP  # 模型一次固定看 5.92 秒


def openvino():
    """回傳 openvino 模組，不能用就回傳 None。它載入時會把使用統計傳給 Google，這裡擋掉。"""
    sys.modules.setdefault("openvino_telemetry", None)
    try:
        import openvino as ov
        ov.Core().get_property("CPU", "FULL_DEVICE_NAME")
        return ov
    except Exception as e:
        print("OpenVINO 不能用，改用 onnxruntime：", repr(e)[:200], flush=True)
        return None


class Separator:
    def __init__(self, path, bins, n_fft, threads):
        """bins 是模型吃的頻率格數，由模型決定；n_fft 要用訓練時的值，用錯音質會明顯變差。"""
        self.bins, self.n = bins, n_fft
        self.window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)).astype("f4")
        norm = np.zeros(LENGTH + n_fft, "f4")
        for i in range(FRAMES):
            norm[i * HOP:i * HOP + n_fft] += self.window ** 2
        self.norm = np.maximum(norm, 1e-6)
        ov = openvino()
        if ov:
            core = ov.Core()
            model = core.read_model(path)
            model.reshape([1, 4, bins, FRAMES])
            net = core.compile_model(model, "CPU", {"PERFORMANCE_HINT": "LATENCY"})
            self.run = lambda x: net(x)[0]
        else:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = threads
            net = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
            name = net.get_inputs()[0].name
            self.run = lambda x: net.run(None, {name: x})[0]

    def voice(self, pcm):
        """(2, n) 的聲音，n 不超過 LENGTH，回傳同樣大小的人聲。"""
        size, half = pcm.shape[1], self.n // 2
        x = np.pad(np.pad(pcm, ((0, 0), (0, LENGTH - size))), ((0, 0), (half, half)), mode="reflect")
        spec = np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, self.n, axis=1)[:, ::HOP] * self.window, axis=2)
        left, right = spec[:, :, :self.bins]
        net_in = np.stack([left.real, left.imag, right.real, right.imag]).transpose(0, 2, 1)[None].astype("f4")
        net_in[:, :, :3] = 0
        y = np.asarray(self.run(net_in))[0].transpose(0, 2, 1)
        out = np.zeros_like(spec)
        out[0, :, :self.bins], out[1, :, :self.bins] = y[0] + 1j * y[1], y[2] + 1j * y[3]
        waves = np.fft.irfft(out, self.n, axis=2) * self.window
        z = np.zeros((2, LENGTH + self.n), "f4")
        for i in range(FRAMES):
            z[:, i * HOP:i * HOP + self.n] += waves[:, i]
        return (z / self.norm)[:, half:half + size]
