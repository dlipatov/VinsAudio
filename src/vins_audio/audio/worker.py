import ctypes
import logging
import multiprocessing as mp
import time

import numpy as np
import sounddevice as sd
import soxr

from vins_audio.application.recovery import Interrupted, RouteReady, Streaming
from vins_audio.audio.capture import Capture
from vins_audio.audio.clock_sync import ClockSync
from vins_audio.audio.devices import STEAM, Devices, MissingDevice
from vins_audio.audio.health import DeviceLost, OutputWatchdog
from vins_audio.audio.pipeline import Isolation
from vins_audio.audio.playback import FastPlayback, Output
from vins_audio.config.paths import DATA_DIR, flag
from vins_audio.config.paths import MODEL_DIR as ROOT
from vins_audio.diagnostics.logs import configure_logging
from vins_audio.models import directml as voice_gpu
from vins_audio.processing.gain import AutoLevel, OutputVolume
from vins_audio.profiles.storage import Profiles, validate
from vins_audio.windows.endpoints import endpoint_id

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


def create_isolation(model, sample, rate, out_rate, update):
    try:
        return model, Isolation(model, sample, rate, out_rate)
    except Exception:
        if not isinstance(model, voice_gpu.GpuModel):
            raise
        model = cpu_model(update)
        return model, Isolation(model, sample, rate, out_rate)


def process_mic(
    stop,
    update,
    output,
    sink,
    mic,
    out_rate,
    profile,
    buffer,
    prepared=None,
    timing=None,
    preloaded=None,
):
    rate = int(mic["default_samplerate"])
    sample = None
    model = None
    initial_mode = output.mode.value if buffer is None else None
    filtered = initial_mode is not None and initial_mode % 2 == 0
    enrolling = buffer is not None or (not profile and filtered)
    fast = prepared is not None
    initial_engine = None
    if fast:
        model, sample, initial_engine = prepared
        prepared = None
    elif filtered:
        if profile:
            sample = profiles.read(profile)
        model = preloaded if preloaded is not None else load_model(rate, update)
    # Finish enrollment and post-filter setup before the first input packet.
    # A fresh capture contains no samples from a previous mode.
    if not enrolling and filtered:
        if initial_engine is None:
            model, initial_engine = create_isolation(model, sample, rate, out_rate, update)
        initial_engine.noise = output.noise.start()
    if enrolling:
        for count in (3, 2, 1):
            update(f"Начни говорить через {count} с")
            if stop.wait(1):
                return
    if stop.is_set():
        return
    capture = Capture(rate)
    warming = not enrolling and filtered and output.silent_start
    if warming:
        capture.preparing = True
        update("Прогреваю фильтр и проверяю выдачу…")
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
        watchdog = OutputWatchdog()
        parent = mp.parent_process()
        while not stop.is_set() and parent is not None and parent.is_alive():
            if not source.active or not sink.active:
                raise DeviceLost("Потеряно аудиоустройство. Проверь подключение.")
            watchdog.check(output.frames)
            generation = output.mode.value
            direct = generation % 2
            if generation != previous:
                first_mode = not enrolling and generation == initial_mode
                play = output.switch(
                    generation, fast and not direct and isinstance(model, voice_gpu.GpuModel)
                )
                sync = (
                    ClockSync(out_rate)
                    if isinstance(play, FastPlayback) and flag("CLOCK_SYNC")
                    else None
                )
                if direct:
                    engine = soxr.ResampleStream(rate, out_rate, 1, quality="LQ")
                elif first_mode and initial_engine is not None:
                    engine = initial_engine
                else:
                    if sample is None and profile:
                        sample = profiles.read(profile)
                    if sample is None:
                        raise ValueError("Для фильтра запиши или выбери образец и запусти заново.")
                    if model is None:
                        model = load_model(rate, update)
                    model, engine = create_isolation(model, sample, rate, out_rate, update)
                    engine.noise = output.noise.start()
                if not direct:
                    engine.timing = timing
                # On a switch, enrollment or recovery, discard the older mode's
                # pending samples. Never reuse a prepared engine after a switch.
                if not first_mode:
                    capture.read(capture.frames_in - capture.frames_out, stop)
                initial_engine = initial_mode = None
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
                backend = "bypass" if direct else ("DirectML" if gpu else "CPU")
                if timing:
                    timing.emit(
                        event="ready",
                        generation=generation,
                        backend=backend,
                        input_rate=rate,
                        output_rate=out_rate,
                        block_ms=block_ms,
                        input_latency=source.latency,
                        output_latency=sink.latency,
                        denoise=not direct and engine.noise is not None,
                    )
            capture.limit_delay(stop)
            if timing:
                timing.begin()
            raw = capture.read(block + first, stop)
            if timing:
                timing.mark("capture_wait")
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
                if timing and direct:
                    timing.mark("bypass")
            except Exception:
                if not gpu:
                    raise
                # Never substitute unfiltered audio. Restart with fresh CPU state.
                output.switch(generation)
                if timing:
                    timing.emit(event="gpu_failed", generation=generation)
                model = cpu_model(update)
                previous = -1
                continue
            if y is not None:
                automatic, percent = output.level_settings()
                if gain is not None:
                    y = gain.process(y, automatic)
                y = volume.process(y, percent)
                if timing:
                    timing.mark("gain")
            elapsed += time.perf_counter() - started
            count += 1
            processed += len(mono)
            if stop.is_set() or generation != output.mode.value:
                continue
            if y is not None and len(y):
                if sync is not None:
                    source_seconds = (capture.frames_in - capture.frames_out) / rate
                    queued_seconds = (play.queued_frames + len(y)) / out_rate
                    sync.update(len(y), source_seconds + queued_seconds)
                    y = sync.process(y)
                    if timing:
                        timing.mark("sync")
                play.send(np.zeros_like(y) if warming else y)
                if timing:
                    timing.mark("send")
                    timing.block(
                        capture,
                        output,
                        play,
                        out_rate,
                        generation,
                        backend,
                        trim_ppm=sync.trim * 1e6 if sync else None,
                    )
                if warming:
                    if not play.started or play.waiting:
                        continue
                    capture.preparing = warming = False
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
                    message = (
                        f"{state}{device}  •  {level:.0f} дБ{boost}  •  {average:.1f}/{block_ms} мс ({load:.0%})\n"
                        f"Пропуски на входе {capture.overflows + capture.dropped}   •   "
                        f"На выходе {output.evictions + output.starvations + play.skips}   •   "
                        f"Драйвер {output.driver_skips + play.driver_skips}{warning}"
                    )
                    update(Streaming(generation, message))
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


def prepare_fast_output(mic, profile, update, output, preloaded=None):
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
        model = preloaded if preloaded is not None else voice_gpu.GpuModel(ROOT)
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


def route_identity(catalog, mic_name, output_name, device):
    source = endpoint_id(catalog.source(mic_name)["index"])
    virtual = endpoint_id(catalog.inputs[output_name])
    sink = endpoint_id(device)
    if source and virtual and sink:
        return (source, virtual, sink)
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
    expected=None,
    timing=None,
    preloaded=None,
    silent_start=False,
):
    catalog = devices()
    if buffer is not None:
        process_mic(stop, update, None, None, catalog.source(mic_name), None, "", buffer)
        return
    device, rate, channels, exclusive = catalog.destination(output_name)
    if profile and not check_only:
        identity = route_identity(catalog, mic_name, output_name, device)
        if expected is not None and expected != identity:
            raise ValueError("Устройства изменились. Проверь маршрут и запусти фильтр вручную.")
        update(RouteReady(identity))
    if preloaded is not None:
        # The UI's sample rate is only a hint. Re-evaluate the selected device
        # and backend in the newly activated worker before using its model.
        if (
            not profile
            or check_only
            or mode.value
            or (
                isinstance(preloaded, voice_gpu.GpuModel)
                != voice_gpu.available(ROOT, catalog.source(mic_name)["default_samplerate"])
            )
        ):
            preloaded = None
    output = Output(mode, auto_level, strength, volume)
    output.silent_start = silent_start
    if (
        exclusive
        and rate == 44100
        and channels == 1
        and profile
        and not check_only
        and not mode.value
    ):
        mic = catalog.source(mic_name)
        result = prepare_fast_output(mic, profile, update, output, preloaded)
        if result is not None:
            sink, prepared = result
            try:
                process_mic(stop, update, output, sink, mic, rate, profile, None, prepared, timing)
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
        if temporary_audio_error(exc):
            raise DeviceLost(f"Проверь, свободен ли выход {output_name}. {exc}") from exc
        raise
    with sink:
        if check_only:
            if not stop.wait(0.45):
                if not sink.active:
                    raise RuntimeError("Выход остановился во время проверки.")
                update("Выход открылся. Микрофон не включался.")
            return
        if not stop.is_set():
            process_mic(
                stop,
                update,
                output,
                sink,
                catalog.source(mic_name),
                rate,
                profile,
                buffer,
                timing=timing,
                preloaded=preloaded,
            )


def temporary_audio_error(exc):
    # PortAudio invalid device, timeout, device unavailable, and host errors.
    # Format, sample-rate and channel errors require manual correction.
    return len(exc.args) >= 2 and exc.args[1] in {
        sd._lib.paUnanticipatedHostError,
        sd._lib.paInvalidDevice,
        sd._lib.paTimedOut,
        sd._lib.paDeviceUnavailable,
    }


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
    expected=None,
    *,
    preloaded=None,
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
            expected,
            preloaded=preloaded,
            silent_start=True,
        )
    except (MissingDevice, DeviceLost, sd.PortAudioError) as exc:
        logging.warning("route interrupted: %s", type(exc).__name__)
        message = "Остановлено. " + str(exc)
        if isinstance(exc, sd.PortAudioError) and not temporary_audio_error(exc):
            events.put(message)
        else:
            events.put(Interrupted(message))
    except Exception as exc:
        logging.error("audio worker stopped: %s", type(exc).__name__)
        events.put("Остановлено. " + str(exc))
    finally:
        if fine_timer:
            timer.timeEndPeriod(1)
