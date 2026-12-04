import logging
import os


def setup_logging(log_dir: str = "data/logs", console: bool = False) -> tuple[logging.Logger, logging.Logger]:
    """Initializes application and error loggers with clean file routing."""
    os.makedirs(log_dir, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    # 1. General Activity Logger -> data/logs/app.log
    app_logger = logging.getLogger("harness.app")
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False

    if not app_logger.handlers:
        app_file = logging.FileHandler(os.path.join(log_dir, "app.log"), encoding="utf-8")
        app_file.setFormatter(formatter)
        app_logger.addHandler(app_file)

        if console:
            stream = logging.StreamHandler()
            stream.setFormatter(formatter)
            app_logger.addHandler(stream)

    # 2. Error-Only Logger -> data/logs/errors.log
    error_logger = logging.getLogger("harness.errors")
    error_logger.setLevel(logging.ERROR)
    error_logger.propagate = False

    if not error_logger.handlers:
        err_file = logging.FileHandler(os.path.join(log_dir, "errors.log"), encoding="utf-8")
        err_file.setFormatter(formatter)
        error_logger.addHandler(err_file)

        if console:
            stream = logging.StreamHandler()
            stream.setFormatter(formatter)
            error_logger.addHandler(stream)

    return app_logger, error_logger


# Default module-level instances ready to import anywhere
app_logger, error_logger = setup_logging()
