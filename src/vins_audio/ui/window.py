import datetime
import logging
import queue
import time
import tkinter as tk
from tkinter import ttk

import numpy as np
import sounddevice as sd

from vins_audio import RELEASE
from vins_audio.application.controller import Controller
from vins_audio.application.recovery import Interrupted, Recovery, RouteReady, Streaming
from vins_audio.audio.devices import STEAM
from vins_audio.audio.worker import devices
from vins_audio.config.paths import DATA_DIR
from vins_audio.profiles.storage import Profiles

profiles = Profiles(DATA_DIR)
DEFAULT_VOLUME = 80


def window(background, instance, Tray):
    from tkinter import messagebox, simpledialog

    win = tk.Tk()
    win.withdraw()
    from tkinter.font import Font

    from vins_audio.ui.widgets import BODY, BOLD, EDGE, MUTED, ModeSwitch, header, show_state, theme

    win.title(f"VINS Audio {RELEASE}")
    win.resizable(False, False)
    theme(win)
    box = ttk.Frame(win, padding=(22, 16, 22, 12))
    box.pack()
    badge = header(box)
    show_state(badge, "idle")
    bypass = tk.BooleanVar(value=False)
    seen_audio = False
    automatic = False
    direct = ModeSwitch(box, bypass, lambda: switch_mode(animate=True))
    direct.pack(fill="x", pady=(0, 5))

    volume_row = ttk.Frame(box)
    volume_row.pack(fill="x", pady=(3, 0))
    ttk.Label(volume_row, text="Громкость микрофона", font=BOLD).pack(side="left")
    reset_volume = ttk.Button(
        volume_row, text="Сброс", cursor="hand2", command=lambda: volume_slider.set(DEFAULT_VOLUME)
    )
    reset_volume.pack(side="right")
    volume_text = ttk.Label(volume_row, width=6, anchor="e", font=BOLD)
    volume_text.pack(side="right")
    volume_slider = ttk.Scale(volume_row, from_=0, to=200, orient="horizontal", length=125)
    volume_slider.pack(side="left", fill="x", expand=True, padx=(10, 4))

    level_row = ttk.Frame(box)
    level_row.pack(fill="x", pady=(3, 0))
    level_title = ttk.Label(level_row, text="Автогромкость", font=BOLD)
    level_title.pack(side="left")
    level_enabled = tk.BooleanVar(value=True)
    level_switch = ModeSwitch(level_row, level_enabled, lambda: change_level(), compact=True)
    level_switch.pack(side="right")

    noise_row = ttk.Frame(box)
    noise_row.pack(fill="x", pady=(3, 0))
    ttk.Label(noise_row, text="Шумоподавление · DPDFNet", font=BOLD).pack(side="left")
    noise_enabled = tk.BooleanVar(value=False)
    noise_switch = ModeSwitch(noise_row, noise_enabled, lambda: change_noise(), compact=True)
    noise_switch.pack(side="right")
    amount_row = ttk.Frame(box)
    amount_row.pack(fill="x", pady=(1, 2))
    ttk.Label(amount_row, text="Интенсивность", foreground=MUTED).pack(side="left")
    amount_text = ttk.Label(amount_row, width=6, anchor="e", font=BOLD)
    amount_text.pack(side="right")
    slider = ttk.Scale(amount_row, from_=1, to=100, orient="horizontal")
    slider.pack(side="left", fill="x", expand=True, padx=10)

    def label(text, size=10):
        w = ttk.Label(
            box,
            text=text,
            font=("Segoe UI", size),
            foreground=MUTED,
            wraplength=480,
            justify="left",
        )
        w.pack(anchor="w", pady=4)
        return w

    def choice(title, action, command):
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(7, 3))
        ttk.Label(row, text=title, font=BOLD).pack(side="left")
        link = ttk.Button(row, text=action, command=command, cursor="hand2")
        link.pack(side="right")
        widget = ttk.Combobox(box, state="readonly", width=56, font=BODY, cursor="hand2")
        widget.pack(fill="x")
        return widget, link

    source, reload_button = choice("Микрофон", "Обновить устройства", lambda: refresh())
    target, check = choice(
        "VINS Microphone · виртуальный выход", "Проверить выход", lambda: launch(True)
    )
    profile, record_button = choice(
        "Образец голоса", "Записать образец…", lambda: launch(recording=True)
    )
    temporary = "Записать на один сеанс при запуске"
    names = profiles.choices()
    initial_error = ""
    try:
        settings = profiles.load()
    except Exception as exc:
        settings = {}
        initial_error = f"Проверь настройки. {exc}"

    from vins_audio.config.settings import Settings

    values = Settings.parse(settings)
    level_enabled.set(values.auto_level == "on")
    level_switch.sync()
    noise_enabled.set(values.noise == "on")
    noise_switch.sync()
    try:
        percent = min(100, max(1, int(values.intensity)))
    except ValueError:
        percent = 75
    try:
        volume_percent = max(0, min(200, int(values.volume)))
    except ValueError:
        volume_percent = DEFAULT_VOLUME
    volume_slider.set(volume_percent)
    volume_text.configure(text=f"{volume_percent}%")
    slider.set(percent)
    amount_text.configure(text=f"{percent}%")
    save_job = None
    selected = settings.get("profile", next(iter(names), ""))
    mic_rates: dict[str, int] = {}

    def save_settings(key):
        profiles.select(
            source.get(),
            target.get(),
            key,
            level_enabled.get(),
            noise_enabled.get(),
            percent,
            volume_percent,
        )

    def refresh(initial=False):
        nonlocal names
        try:
            if not initial:
                # The UI process has no streams. Refresh its cached PortAudio list.
                sd._terminate()
                sd._initialize()
            catalog = devices()
            mic_rates.clear()
            mic_rates.update(
                (name, int(info["default_samplerate"]))
                for name, info in catalog.mics.items()
                if isinstance(info, dict) and info.get("default_samplerate")
            )
            source.configure(values=list(catalog.mics))
            target.configure(values=list(catalog.routes))
            if initial or not source.get() or not target.get():
                usb = [n for n in catalog.mics if "USB Audio Device" in n]
                steam = [n for n in catalog.routes if STEAM in n]
                if not source.get():
                    source.set(values.mic or (usb[0] if len(usb) == 1 else ""))
                if not target.get():
                    target.set(values.output or (steam[0] if len(steam) == 1 else ""))
            else:
                status.configure(text="Список обновлён. Проверь выбранные устройства.")
            names = profiles.choices()
            profile.configure(values=[*names.values(), temporary])
            if initial or profile.get() != temporary:
                profile.set(names.get(selected, "Образец не найден" if selected else temporary))
            missing = []
            if source.get() not in catalog.mics:
                missing.append("вход")
            if target.get() not in catalog.routes:
                missing.append("виртуальный выход")
            if initial and not missing and not settings and not initial_error and selected:
                save_settings(selected)
            if not catalog.routes:
                status.configure(
                    text="Виртуальный выход не найден. Проверь драйвер и обнови устройства."
                )
            elif missing:
                status.configure(text="Выбери доступные устройства — " + ", ".join(missing) + ".")
        except Exception as exc:
            status.configure(text=f"Не удалось обновить список. {exc}")

    def persist(event=None):
        nonlocal selected
        name = next((key for key, title in names.items() if title == profile.get()), selected)
        try:
            save_settings(name)
        except Exception as exc:
            status.configure(text=f"Не удалось сохранить настройки. {exc}")
            return False
        selected = name
        status.configure(text="Настройки сохранены для следующего запуска.")
        if profile.get() == temporary:
            status.configure(
                text="После отсчёта говори 5 секунд. Образец для автозапуска не изменится."
            )
        controls(False)
        prepare_filter()
        return True

    def save_recording():
        nonlocal names
        show()
        default = datetime.datetime.now().strftime("Голос %Y-%m-%d %H-%M-%S")
        while True:
            name = simpledialog.askstring(
                "Образец голоса",
                "Имя нового образца для запуска VINS Audio",
                initialvalue=default,
                parent=win,
            )
            if name is None:
                status.configure(text="Запись отменена. Образец не сохранён.")
                return
            try:
                assert buffer is not None
                key = profiles.save(name, np.frombuffer(buffer, dtype=np.float32))
                break
            except (ValueError, OSError) as exc:
                messagebox.showerror("Не удалось сохранить", str(exc), parent=win)
        names = profiles.choices()
        profile.configure(values=[*names.values(), temporary])
        profile.set(names[key])
        if persist():
            status.configure(text="Образец сохранён и выбран для запуска и автозагрузки.")

    def start_text():
        if bypass.get():
            return "Запустить без фильтра"
        return (
            "Запустить и дать образец" if profile.get() == temporary else "Запустить с моим голосом"
        )

    def change_level():
        try:
            save_settings(selected)
        except Exception as exc:
            level_enabled.set(bool(auto_level.value))
            messagebox.showerror("Не удалось сохранить автогромкость", str(exc), parent=win)
        auto_level.value = level_enabled.get()
        level_switch.sync(animate=True)
        sync_level()

    def change_noise():
        try:
            save_settings(selected)
        except Exception as exc:
            noise_enabled.set(bool(strength.value))
            messagebox.showerror("Не удалось сохранить шумоподавление", str(exc), parent=win)
        else:
            strength.value = percent if noise_enabled.get() else 0
            if process is not None:
                # Keep the bypass bit. Flush old playback and reset both streams
                # only when changing delay, never when dragging the slider.
                assert mode is not None
                mode.value += 2
                status.configure(text="Переключаю шумоподавление…")
        noise_switch.sync(animate=True)
        sync_level()

    def save_sliders():
        nonlocal save_job
        save_job = None
        try:
            save_settings(selected)
        except Exception as exc:
            messagebox.showerror("Не удалось сохранить настройки", str(exc), parent=win)

    def adjust_volume(value):
        nonlocal volume_percent
        volume_percent = max(0, min(200, round(float(value))))
        volume.value = volume_percent
        volume_text.configure(text=f"{volume_percent}%")
        schedule_save()

    def adjust(value):
        nonlocal percent
        percent = max(1, min(100, round(float(value))))
        amount_text.configure(text=f"{percent}%")
        if noise_enabled.get():
            strength.value = percent
        schedule_save()

    def schedule_save():
        nonlocal save_job
        if save_job is not None:
            win.after_cancel(save_job)
        save_job = win.after(300, save_sliders)

    def sync_level():
        locked = process is not None and (checking or recording_now or deadline is not None)
        manual = not locked and not level_enabled.get()
        for widget in (volume_slider, reset_volume, volume_text):
            widget.configure(state="normal" if manual else "disabled")
        active = not bypass.get() and not locked
        level_switch.set_enabled(active)
        noise_switch.set_enabled(active)
        slider.configure(state="normal" if active and noise_enabled.get() else "disabled")
        level_title.configure(
            text="Автогромкость" if not bypass.get() else "Автогромкость · только с VINS Engine"
        )

    def switch_mode(animate=False):
        nonlocal seen_audio, automatic
        sync_level()
        if process is not None:
            assert mode is not None
            seen_audio = False
            automatic = False
            mode.value += 1
            status.configure(text="Переключаю режим…")
            indicate("starting", "Переключаю режим")
        else:
            button.configure(text=start_text(), style=start_style())
        direct.sync(animate=animate)

    def start_style():
        return "Raw.TButton" if bypass.get() else "Go.TButton"

    tk.Frame(box, bg=EDGE, height=1).pack(fill="x", pady=(16, 6))
    text_font = Font(win, font=BODY)
    detail = ttk.Frame(box)
    detail.pack(fill="x", pady=4)
    detail.columnconfigure(0, weight=1)
    detail.rowconfigure(0, minsize=2 * text_font.metrics("linespace") + 6)
    status = ttk.Label(
        detail,
        text="В приложении для звонков выбери тот же виртуальный микрофон.",
        font=text_font,
        foreground=MUTED,
        width=1,
        anchor="w",
        justify="left",
    )
    status.grid(row=0, column=0, sticky="ew")
    detail.bind("<Configure>", lambda e: status.configure(wraplength=max(100, e.width - 4)))
    refresh(True)
    mode = buffer = None
    recording_now = False
    actions: queue.SimpleQueue[str] = queue.SimpleQueue()
    try:
        tray = Tray(actions.put)
    except Exception as exc:
        tray = None
        label(f"Значок недоступен. Окно останется на панели задач. {exc}", 10)
    controller = Controller()
    ctx = controller.context
    auto_level = ctx.RawValue("b", int(level_enabled.get()))
    strength = ctx.RawValue("i", percent if noise_enabled.get() else 0)
    volume = ctx.RawValue("i", volume_percent)
    volume_slider.configure(command=adjust_volume)
    slider.configure(command=adjust)
    process = events = stop = None
    closing = False
    deadline = None
    retry_at = None
    recovery = Recovery()
    interrupted = False
    active_key = ""
    checking = False
    last_tray_attempt = time.monotonic()

    def prepare_filter(event=None):
        if closing or process is not None or retry_at is not None:
            return
        rate = mic_rates.get(source.get())
        if (
            not rate
            or not target.get()
            or bypass.get()
            or not selected
            or names.get(selected) != profile.get()
        ):
            controller.discard()
            return
        try:
            controller.prepare(rate, auto_level, strength, volume)
        except Exception as exc:
            # Normal startup remains available even if preparation failed.
            logging.warning("Preparation unavailable: %s", type(exc).__name__)

    def indicate(state, text):
        visual = state
        if state == "starting":
            if deadline is not None:
                visual = "stopping"
            elif recording_now:
                visual = "record"
        show_state(badge, visual)
        if tray:
            tray.update(state, text, process is not None or retry_at is not None)

    def show():
        if not closing:
            win.deiconify()
            win.state("normal")
            win.lift()
            win.focus_force()

    def hide():
        controller.discard()
        if not closing and tray and tray.visible:
            win.withdraw()
        elif not closing:
            win.iconify()

    def minimize(event):
        if (
            event.widget is win
            and not closing
            and tray
            and tray.visible
            and win.state() == "iconic"
        ):
            win.after_idle(hide)

    def controls(busy):
        sync_level()
        for widget in (profile, source, target):
            widget.configure(state="disabled" if busy else "readonly")
        for widget in (check, record_button, reload_button):
            widget.configure(state="disabled" if busy else "normal")
        direct.set_enabled(
            not busy or (process is not None and not checking and not recording_now and seen_audio)
        )
        button.configure(style="Stop.TButton" if busy else start_style())
        button.configure(text="Остановить" if busy else start_text(), state="normal")

    def request_stop():
        nonlocal deadline, retry_at, automatic
        controller.discard()
        automatic = False
        retry_at = None
        if process is None:
            controls(False)
            status.configure(text="Остановлено.")
            indicate("idle", "Остановлен")
        elif deadline is None:
            direct.set_enabled(False)
            noise_switch.set_enabled(False)
            slider.configure(state="disabled")
            volume_slider.configure(state="disabled")
            reset_volume.configure(state="disabled")
            level_switch.set_enabled(False)
            assert stop is not None
            stop.set()
            deadline = time.monotonic() + 4
            button.configure(state="disabled")
            status.configure(text="Останавливаю…")
            indicate("starting", "Остановка")

    def failed(message, transient=False):
        nonlocal retry_at
        delay = recovery.retry(
            startup=automatic and not seen_audio,
            eligible=transient
            and (automatic or seen_audio)
            and active_key == selected
            and selected in names
            and not (checking or recording_now or closing),
        )
        if delay is not None and not closing:
            retry_at = time.monotonic() + delay
            status.configure(text=f"{message}\nПовтор через {delay} с.")
            controls(True)
            indicate("starting", f"Повтор запуска через {delay} с")
        else:
            status.configure(text=message)
            controls(False)
            indicate("error", "Ошибка запуска. Нажми для подробностей.")
            show()

    def launch(check_only=False, auto=False, saved=False, recording=False, retry=False):
        nonlocal process, events, stop, deadline, automatic, checking, seen_audio, retry_at
        nonlocal mode, buffer, recording_now
        nonlocal recovery, interrupted, active_key
        if closing:
            return
        if process is not None or retry_at is not None:
            request_stop()
            return
        automatic, checking, seen_audio = auto, check_only, False
        if not retry:
            recovery = Recovery()
        interrupted = False
        deadline = None
        recording_now = recording
        if saved or recording or check_only:
            bypass.set(False)
            switch_mode()
        if auto and not retry and (not source.get() or not target.get()):
            refresh()
        if saved:
            if selected not in names:
                automatic = False
                failed("Для запуска запиши образец или выбери сохранённый.")
                return
            profile.set(names[selected])
        key = "" if profile.get() == temporary else selected
        active_key = key
        if not (recording or check_only or bypass.get()) and key and key not in names:
            failed("Выбери доступный образец или запиши новый.")
            return
        if not (recording or check_only or bypass.get()) and key:
            prepare_filter()
        try:
            child = controller.start(
                check_only,
                key,
                source.get(),
                target.get(),
                bypass.get(),
                recording,
                auto_level,
                strength,
                volume,
                recovery.route,
            )
            stop, events, mode, buffer = child.stop, child.events, child.mode, child.buffer
        except Exception as exc:
            if events is not None:
                events.close()
            events = stop = None
            failed(f"Запуск не удался. {exc}")
            return
        process = child.process
        controls(True)
        status.configure(text="Подготовка записи…" if recording else "Запуск…")
        indicate("starting", "Запуск")

    def close():
        nonlocal closing
        closing = True
        if save_job is not None:
            win.after_cancel(save_job)
            save_sliders()
        request_stop()
        button.configure(state="disabled")
        check.configure(state="disabled")

    def poll():
        nonlocal process, events, stop, seen_audio, retry_at, last_tray_attempt, buffer
        nonlocal interrupted
        controller.expire()
        if instance.requested():
            show()
            prepare_filter()
        while not actions.empty() and not closing:
            action = actions.get_nowait()
            if action == "show":
                show()
                prepare_filter()
            elif action == "toggle":
                launch(saved=True)
            elif action == "exit":
                close()
        now = time.monotonic()
        if tray and not tray.visible and now - last_tray_attempt > 3:
            last_tray_attempt = now
            tray.restore()
            if not tray.visible:
                show()
        if not closing and retry_at is not None and now >= retry_at:
            retry_at = None
            launch(auto=True, saved=True, retry=True)
        if process is not None:
            assert events is not None
            if deadline and now > deadline and process.is_alive():
                process.terminate()
            exited = not process.is_alive()
            while True:
                try:
                    message = events.get_nowait()
                except (queue.Empty, EOFError, OSError):
                    break
                if deadline is None:
                    if isinstance(message, RouteReady):
                        recovery.route = message.route
                        continue
                    if isinstance(message, Interrupted):
                        interrupted = True
                        message = message.message
                    if isinstance(message, Streaming):
                        if mode is None or message.generation != mode.value:
                            continue
                        message = message.message
                        seen_audio = True
                        direct.set_enabled(True)
                        if bypass.get():
                            indicate("direct", "Без фильтра. Слышны все звуки")
                        else:
                            recovery.streaming(now)
                            indicate("active", "Фильтр работает")
                    status.configure(text=message)
            if exited:
                process.join()
                code = process.exitcode
                events.close()
                process.close()
                process = events = stop = None
                if not closing:
                    message = status.cget("text")
                    retryable = interrupted and not code and not bypass.get()
                    bypass.set(False)
                    switch_mode()
                    controls(False)
                    if deadline is not None:
                        status.configure(text="Остановлено. Микрофон отключён в этой программе.")
                        indicate("idle", "Остановлен")
                    elif recording_now and not code and message.startswith("Образец готов"):
                        indicate("idle", "Остановлен")
                        save_recording()
                    elif checking and not code and message.startswith("Выход открылся"):
                        indicate("idle", "Остановлен")
                    else:
                        if code or message.startswith(("Фильтр работает", "Без фильтра")):
                            message = f"Аудиопроцесс завершён (код {code}). Попробуй ещё раз."
                        failed(message, transient=retryable)
                buffer = None
        if closing and process is None:
            win.destroy()
        else:
            win.after(120, poll)

    button = ttk.Button(box, text=start_text(), command=launch, cursor="hand2")
    button.bind("<Enter>", prepare_filter)
    button.pack(fill="x", pady=(8, 6))
    row = ttk.Frame(box)
    row.pack(fill="x")
    ttk.Button(
        row, text="Свернуть в трей" if tray else "Свернуть", command=hide, cursor="hand2"
    ).pack(side="left")
    ttk.Button(row, text="Выйти из VINS Audio", command=close, cursor="hand2").pack(side="right")
    for widget in (source, target, profile):
        widget.bind("<<ComboboxSelected>>", persist)
    switch_mode()
    win.bind("<Unmap>", minimize)
    win.protocol("WM_DELETE_WINDOW", hide if tray else close)
    try:
        if not background or not tray or not tray.visible:
            show()
        if initial_error:
            failed(initial_error)
        elif background:
            launch(auto=True, saved=True)
        else:
            prepare_filter()
        poll()
        win.mainloop()
    finally:
        controller.discard()
        if process is not None:
            assert stop is not None
            stop.set()
            process.join(2)
            if process.is_alive():
                process.terminate()
        if tray:
            tray.close()
