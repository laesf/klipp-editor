import time
from proglog import ProgressBarLogger

class InterruptedError(Exception):
    pass

class RenderLogger(ProgressBarLogger):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self._start_time = time.time()

    def bars_callback(self, bar, attr, value, old_value=None):
        if bar == "t":
            total = self.bars[bar].get("total", 0)
            if total > 0:
                fraction = value / total
                elapsed = time.time() - self._start_time
                if fraction > 0:
                    eta_seconds = (elapsed / fraction) * (1 - fraction)
                    self.callback(fraction, elapsed, eta_seconds)
                else:
                    self.callback(fraction, elapsed, None)