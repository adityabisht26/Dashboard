"""Load of the computer the backend runs on: CPU, memory, temperatures, GPU.

Read from psutil and from /sys. The GPU load comes from the Jetson's own file where there is one, otherwise
from `nvidia-smi` where that exists, otherwise it is reported as not available: nothing is estimated.
`nvidia-smi` takes tens of milliseconds, so the reading is done by a thread of its own, every few seconds.

No ROS imports.
"""
import glob
import os
import shutil
import subprocess
import threading
import time

import psutil

JETSON_GPU_LOAD = ('/sys/devices/platform/gpu.0/load', '/sys/devices/gpu.0/load',
                   '/sys/devices/platform/bus@0/17000000.gpu/load', '/sys/devices/platform/17000000.gpu/load',
                   '/sys/devices/platform/17000000.ga10b/load', '/sys/devices/17000000.ga10b/load')


def megabytes(count):
    return int(round(count / 1048576.0))


def temperatures(limit=8):
    """{name: degrees C} of the temperature sensors the system offers."""
    found = {}
    try:
        sensors = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        sensors = {}
    for chip, entries in sensors.items():
        for number, entry in enumerate(entries):
            if entry.current is None or not -40.0 < entry.current < 150.0:
                continue
            name = entry.label or (chip if len(entries) == 1 else '%s %d' % (chip, number))
            found.setdefault(name, round(float(entry.current), 1))
    if not found:                                   # thermal zones, as on a Jetson
        for zone in sorted(glob.glob('/sys/class/thermal/thermal_zone*')):
            try:
                with open(os.path.join(zone, 'type')) as kind, open(os.path.join(zone, 'temp')) as value:
                    degrees = int(value.read().strip()) / 1000.0
                    if -40.0 < degrees < 150.0:
                        found.setdefault(kind.read().strip(), round(degrees, 1))
            except (OSError, ValueError):
                continue
    return dict(list(found.items())[:limit])


def jetson_gpu():
    """GPU load in percent from the Jetson's own file, or None."""
    for path in JETSON_GPU_LOAD:
        try:
            with open(path) as source:
                return {'load': round(int(source.read().strip()) / 10.0, 1), 'source': path}
        except (OSError, ValueError):
            continue
    return None


def nvidia_smi_gpu(timeout_s=3.0):
    """GPU load, memory and temperature from nvidia-smi, or None."""
    tool = shutil.which('nvidia-smi')
    if tool is None:
        return None
    try:
        text = subprocess.run([tool, '--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu',
                               '--format=csv,noheader,nounits'], capture_output=True, text=True,
                              timeout=timeout_s, check=True).stdout
        load, used, total, degrees = [float(part) for part in text.strip().splitlines()[0].split(',')]
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return {'load': load, 'memory_used_mb': int(used), 'memory_total_mb': int(total), 'temperature': degrees,
            'source': 'nvidia-smi'}


class SystemStats:
    def __init__(self, gpu_period_s=5.0):
        self.process = psutil.Process()
        self.gpu, self.gpu_period_s = None, gpu_period_s
        psutil.cpu_percent(None)
        self.process.cpu_percent(None)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._watch_gpu, name='gpu', daemon=True)
        self.thread.start()

    def _watch_gpu(self):
        reader = None
        while not self.stop.is_set():
            if reader is None:
                reader = next((r for r in (jetson_gpu, nvidia_smi_gpu) if r() is not None), None)
            self.gpu = reader() if reader is not None else None
            self.stop.wait(self.gpu_period_s if reader is not None else 30.0)

    def read(self):
        """The readings as a plain dict. CPU percentages are means since the last call."""
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
        cores = psutil.cpu_percent(None, percpu=True)
        return {
            'cpu': round(sum(cores) / max(len(cores), 1), 1), 'cores': [round(c) for c in cores],
            'ram_used_mb': megabytes(memory.total - memory.available), 'ram_total_mb': megabytes(memory.total),
            'swap_used_mb': megabytes(swap.used), 'swap_total_mb': megabytes(swap.total),
            'temperatures': temperatures(), 'gpu': self.gpu,
            'backend': {'cpu': round(self.process.cpu_percent(None), 1),
                        'ram_mb': megabytes(self.process.memory_info().rss)},
            'uptime_s': int(time.time() - psutil.boot_time()),
        }

    def close(self):
        self.stop.set()
