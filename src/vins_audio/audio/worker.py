import ctypes
import logging
import multiprocessing as mp
import time

import numpy as np
import sounddevice as sd
import soxr

from vins_audio.audio.capture import Capture
from vins_audio.audio.devices import STEAM, Devices
from vins_audio.audio.pipeline import Isolation
from vins_audio.audio.playback import FastPlayback, Output
from vins_audio.config.paths import DATA_DIR, flag
from vins_audio.config.paths import MODEL_DIR as ROOT
from vins_audio.diagnostics.logs import configure_logging
from vins_audio.models import directml as voice_gpu
from vins_audio.processing.gain import AutoLevel, OutputVolume
from vins_audio.profiles.storage import Profiles, validate

MSEC = 48
profiles = Profiles(DATA_DIR)


def devices():
    return Devices(sd.query_devices(), sd.query_hostapis())


def record(capture, stop, update):
    chunks = []
    for i in range(50):
        if i % 10 == 0:
            update(
                f"Говори ещё {5 - i // 10} с. «Сегодня я проверяю, как звучит мой голос. "
                "Меня хорошо слышно?»"
            )
        data = capture.read(capture.rate // 10, stop)
        if data is None:
            return None
        chunks.append(data)
    if capture.overflows or capture.dropped:
        raise ValueError("Пропуски звука. Повтори запись.")
    take = np.concatenate(chunks)
    sample = soxr.resample(take[:, 0].copy(), capture.rate, 16000)
    validate(sample)
    return sample


def cpu_model(update):
    from vins_audio.models.cpu import CpuModel

    update("Загружаю модель VoxLock на CPU…")
    return CpuModel(ROOT)


def load_model(rate, update):
    if voice_gpu.available(ROOT, rate):
        try:
            update("Подготавливаю VoxLock на видеокарте…")
            return voice_gpu.GpuModel(ROOT)
        except Exception:
            # A missing GPU, incompatible driver or model must not disable calls.
            logging.warning("DirectML unavailable, switching to CPU")
    return cpu_model(update)


def process_mic(stop, update, output, sink, mic, out_rate, profile, buffer, prepared=None):
    rate = int(mic["default_samplerate"])
    sample = None
    model = None
    enrolling = buffer is not None or (not profile and not output.mode.value)
    fast = prepared is not None
    if fast:
        model, sample, engine = prepared
    elif buffer is None and not output.mode.value:
        if profile:
            sample = profiles.read(profile)
        model = load_model(rate, update)
    if enrolling:
        for count in (3, 2, 1):
            update(f"Начни говорить через {count} с")
            if stop.wait(1):
                return
    if stop.is_set():
        return
    capture = Capture(rate)
    with sd.InputStream(
        device=mic["index"],
        channels=min(mic["max_input_channels"], 2),
        samplerate=rate,
        dtype="float32",
        blocksize=0,
        latency="high",
        callback=capture.callback,
    ) as source:
        if enrolling:
            sample = record(capture, stop, update)
            if sample is None:
                return
            if buffer is not None:
                np.frombuffer(buffer, dtype=np.float32)[:] = sample
                update("Образец готов. Укажи имя и сохрани запись.")
                return
        previous = -1
        parent = mp.parent_process()
        while not stop.is_set() and parent is not None and parent.is_alive():
            if not source.active or not sink.active:
                raise RuntimeError("Потеряно аудиоустройство. Проверь подключение.")
            generation = output.mode.value
            direct = generation % 2
            if generation != previous:
                play = output.switch(
                    generation, fast and not direct and isinstance(model, voice_gpu.GpuModel)
                )
                if direct:
                    engine = soxr.ResampleStream(rate, out_rate, 1, quality="LQ")
                elif prepared is not None:
                    prepared = None
                else:
                    if sample is None and profile:
                        sample = profiles.read(profile)
                    if sample is None:
                        raise ValueError("Для фильтра запиши или выбери образец и запусти заново.")
                    if model is None:
                        model = load_model(rate, update)
                    try:
                        engine = Isolation(model, sample, rate, out_rate)
                    except Exception:
                        if not isinstance(model, voice_gpu.GpuModel):
                            raise
                        model = cpu_model(update)
                        engine = Isolation(model, sample, rate, out_rate)
                if not direct:
                    engine.noise = output.noise.start()
                # Discard audio captured before this mode or during model loading.
                capture.read(capture.frames_in - capture.frames_out, stop)
                previous = generation
                gain = AutoLevel(out_rate) if not direct and output.auto_level is not None else None
                volume = OutputVolume(out_rate, output.level_settings()[1])
                gpu = not direct and isinstance(model, voice_gpu.GpuModel)
                block_ms = 10 if direct else (voice_gpu.BLOCK_MS if gpu else MSEC)
                block = round(rate * block_ms / 1000)
                # With the initial reflection padding the GPU needs one extra hop.
                first = round(rate * voice_gpu.FIRST_EXTRA_MS / 1000) if gpu else 0
                last = elapsed = 0.0
                processed = count = 0
            capture.limit_delay(stop)
            raw = capture.read(block + first, stop)
            if first and isinstance(play, FastPlayback):
                # At 48 kHz the first 32 ms typically arrive in four USB
                # packets. A 58 ms lead after that absorbs callback jitter.
                play.start_at = time.perf_counter() + 0.058
            first = 0
            if raw is None:
                break
            if generation != output.mode.value:
                continue  # The user switched while capture.read was blocked.
            started = time.perf_counter()
            mono = np.ascontiguousarray(raw[:, 0])
            try:
                y = engine.resample_chunk(mono) if direct else engine.process(mono)
            except Exception:
                if not gpu:
                    raise
                # Never substitute unfiltered audio. Restart with fresh CPU state.
                output.switch(generation)
                model = cpu_model(update)
                previous = -1
                continue
            if y is not None:
                automatic, percent = output.level_settings()
                if gain is not None:
                    y = gain.process(y, automatic)
                y = volume.process(y, percent)
            elapsed += time.perf_counter() - started
            count += 1
            processed += len(mono)
            if stop.is_set() or generation != output.mode.value:
                continue
            if y is not None and len(y):
                play.send(y)
                if time.monotonic() - last > 0.6:
                    last = time.monotonic()
                    level = 20 * np.log10(1e-6 + np.max(np.abs(y)))
                    load = elapsed * rate / processed
                    state = "Без фильтра" if direct else "Фильтр работает"
                    device = "" if direct else (" GPU" if gpu else " CPU")
                    average = 1000 * elapsed / count
                    boost = f"  •  Авто {gain.gain_db:+.0f} дБ" if gain and automatic else ""
                    warning = (
                        "\nDPDFNet отключён. " + output.noise.error[:100]
                        if not direct and output.noise.error
                        else ""
                    )
                    update(
                        f"{state}{device}  •  {level:.0f} дБ{boost}  •  {average:.1f}/{block_ms} мс ({load:.0%})\n"
                        f"Пропуски на входе {capture.overflows + capture.dropped}   •   "
                        f"На выходе {play.skips}   •   Драйвер {play.driver_skips}{warning}"
                    )
                    elapsed = processed = count = 0


def steam_wave_device():
    # Match the Steam microphone pair only. Never fall back to speakers.
    hosts = sd.query_hostapis()
    matches = [
        d["index"]
        for d in sd.query_devices()
        if d["max_output_channels"]
        and d["name"].endswith("(" + STEAM + " Wave)")
        and hosts[d["hostapi"]]["name"] == "Windows WDM-KS"
    ]
    return matches[0] if len(matches) == 1 else None


def prepare_fast_output(mic, profile, update, output):
    if flag("COMPAT") or not voice_gpu.available(ROOT, mic["default_samplerate"]):
        return None
    device = steam_wave_device()
    if device is None:
        return None
    sample = profiles.read(profile)
    sink = None
    try:
        # Preparing DirectML can block Python callbacks. Start the KS stream last.
        update("Подготавливаю VoxLock на видеокарте…")
        model = voice_gpu.GpuModel(ROOT)
        engine = Isolation(model, sample, 48000, 44100)
        sink = sd.OutputStream(
            device=device,
            channels=1,
            samplerate=44100,
            dtype="int32",
            latency=0.016,
            callback=output.callback,
        )
        output.ks = True
        sink.start()
        if not sink.active:
            raise RuntimeError("Steam недоступен через WDM-KS.")
        return sink, (model, sample, engine)
    except Exception:
        if sink is not None:
            sink.close()
        output.ks = False
        update("Возвращаюсь к обычному режиму WASAPI…")
        return None


def run(
    stop,
    update,
    check_only,
    profile,
    mic_name,
    output_name,
    mode,
    buffer,
    auto_level=None,
    strength=None,
    volume=None,
):
    catalog = devices()
    if buffer is not None:
        process_mic(stop, update, None, None, catalog.source(mic_name), None, "", buffer)
        return
    device, rate, channels, exclusive = catalog.destination(output_name)
    output = Output(mode, auto_level, strength, volume)
    if (
        exclusive
        and rate == 44100
        and channels == 1
        and profile
        and not check_only
        and not mode.value
    ):
        mic = catalog.source(mic_name)
        result = prepare_fast_output(mic, profile, update, output)
        if result is not None:
            sink, prepared = result
            try:
                process_mic(stop, update, output, sink, mic, rate, profile, None, prepared)
            finally:
                sink.close()
            return
    update("Проверяю виртуальный выход…")
    try:
        sink = sd.OutputStream(
            device=device,
            samplerate=rate,
            channels=channels,
            dtype="int32",
            extra_settings=sd.WasapiSettings(exclusive=exclusive),
            callback=output.callback,
        )
    except sd.PortAudioError as exc:
        raise RuntimeError(f"Проверь, свободен ли выход {output_name}. {exc}") from exc
    with sink:
        if check_only:
            if not stop.wait(0.45):
                if not sink.active:
                    raise RuntimeError("Выход остановился во время проверки.")
                update("Выход открылся. Микрофон не включался.")
            return
        if not stop.is_set():
            process_mic(stop, update, output, sink, catalog.source(mic_name), rate, profile, buffer)


def audio_worker(
    stop,
    events,
    check_only,
    profile,
    mic_name,
    output_name,
    mode,
    buffer,
    auto_level=None,
    strength=None,
    volume=None,
):
    configure_logging("worker")
    timer = ctypes.windll.winmm
    fine_timer = timer.timeBeginPeriod(1) == 0
    try:
        run(
            stop,
            events.put,
            check_only,
            profile,
            mic_name,
            output_name,
            mode,
            buffer,
            auto_level,
            strength,
            volume,
        )
    except Exception as exc:
        logging.error("audio worker stopped: %s", type(exc).__name__)
        events.put("Остановлено. " + str(exc))
    finally:
        if fine_timer:
            timer.timeEndPeriod(1)
