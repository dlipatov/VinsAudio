import re

STEAM = "Steam Streaming Microphone"


class MissingDevice(ValueError):
    """Selected endpoint is absent and may reappear."""


def virtual_pair(name):
    # Match the recording and playback ends by driver, including numbered cables.
    if STEAM in name:
        return STEAM
    cable = re.search(r"\(([^()]*(?:VB-Audio .*Cable|Virtual Audio Cable)[^()]*)\)$", name, re.I)
    if cable:
        driver = cable[1].casefold()
        if "virtual audio cable" in driver:
            return name.casefold()
        return driver


class Devices:
    def __init__(self, devices, hosts):
        wasapi = [d for d in devices if hosts[d["hostapi"]]["name"] == "Windows WASAPI"]
        inputs = [d for d in wasapi if d["max_input_channels"]]
        outputs = [d for d in wasapi if d["max_output_channels"]]
        self.mics = {}
        self.routes = {}
        self.inputs = {item["name"]: item["index"] for item in inputs}
        self.ambiguous = set()
        for mic in inputs:
            name = mic["name"]
            if sum(d["name"] == name for d in inputs) != 1:
                self.ambiguous.add(name)
                continue  # Ambiguous after hotplug. Never pick an arbitrary device.
            pair = virtual_pair(name)
            if not pair:
                self.mics[name] = mic
                continue
            matches = [d for d in outputs if virtual_pair(d["name"]) == pair]
            if len(matches) > 1 or sum(virtual_pair(d["name"]) == pair for d in inputs) > 1:
                self.ambiguous.add(name)
            elif len(matches) == 1:
                self.routes[name] = matches[0]
                if pair == STEAM and (mic["max_input_channels"], mic["default_samplerate"]) != (
                    1,
                    44100,
                ):
                    self.routes[name] = None

    def source(self, name):
        if name in self.ambiguous:
            raise ValueError("Найдено несколько микрофонов с одинаковым именем.")
        if name not in self.mics:
            raise MissingDevice("Микрофон недоступен. Подключи его или выбери другой вход.")
        return self.mics[name]

    def destination(self, name):
        if name in self.ambiguous:
            raise ValueError("Найдено несколько устройств виртуальной пары.")
        if name not in self.routes:
            raise MissingDevice("Нет выбранной виртуальной пары. Проверь драйвер и обнови список.")
        device = self.routes[name]
        if device is None:
            raise ValueError("Для микрофона Steam нужен формат моно, 32 бита, 44100 Гц.")
        if virtual_pair(name) == STEAM:
            return device["index"], 44100, 1, True
        return (
            device["index"],
            int(device["default_samplerate"]),
            min(2, device["max_output_channels"]),
            False,
        )
