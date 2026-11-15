import time
from proglog import ProgressBarLogger

class InterruptedError(Exception):
    pass

class RenderLogger(ProgressBarLogger):
    def __init__(self, on_progress):
        super().__init__()
        self.on_progress = on_progress
        self._start_time = time.time()

    def callback(self, **kwargs):
        # 3. BONUS: Sovrascriviamo il metodo originale (vuoto) per silenziare
        # i messaggi di MoviePy nel terminale e mantenerlo pulito
        pass

    def bars_callback(self, bar, attr, value, old_value=None):
        if bar == "t":
            total = self.bars[bar].get("total", 0)
            if total > 0:
                fraction = value / total
                elapsed = time.time() - self._start_time
                if fraction > 0:
                    eta_seconds = (elapsed / fraction) * (1 - fraction)
                    self.on_progress(fraction, elapsed, eta_seconds)
                else:
                    self.on_progress(fraction, elapsed, None)
