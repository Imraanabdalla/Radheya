import logging
from logging.handlers import RotatingFileHandler

from config.settings import LOG_DIR


def _setup() -> logging.Logger:
    log = logging.getLogger("assistant")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    fh = RotatingFileHandler(LOG_DIR / "assistant.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    sh.setLevel(logging.WARNING)
    log.addHandler(fh)
    log.addHandler(sh)
    return log


logger = _setup()


def get_logger(name: str) -> logging.Logger:
    return logger.getChild(name)
