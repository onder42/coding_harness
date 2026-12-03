import os
import logging

os.makedirs("data/logs", exist_ok=True)
formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

# 1. General Activity Logger -> data/app.log + console
app_logger = logging.getLogger("app")
app_logger.setLevel(logging.INFO)
app_logger.propagate = False

if not app_logger.handlers:
    app_file = logging.FileHandler("data/logs/app.log")
    app_file.setFormatter(formatter)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    app_logger.addHandler(app_file)
    app_logger.addHandler(console)

# 2. Error-Only Logger -> data/errors.log + console
error_logger = logging.getLogger("errors")
error_logger.setLevel(logging.ERROR)
error_logger.propagate = False

if not error_logger.handlers:
    err_file = logging.FileHandler("data/logs/errors.log")
    err_file.setFormatter(formatter)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    error_logger.addHandler(err_file)
    error_logger.addHandler(console)
