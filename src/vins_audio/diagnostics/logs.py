import logging
from logging.handlers import RotatingFileHandler

from vins_audio.config.paths import DATA_DIR


def configure_logging(name: str) -> None:
    folder = DATA_DIR / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        folder / (name + ".log"), maxBytes=512 * 1024, backupCount=3, encoding="utf8"
    )
    logging.basicConfig(
        handlers=[handler], format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO
    )
