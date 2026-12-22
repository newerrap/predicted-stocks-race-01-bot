import json
import os
import shutil
import sys


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    src_path = os.path.join(script_dir, "PREDICTED.json")

    with open(src_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    handle = data.get("handle")
    print(handle)

    dest_dir = "/output"
    try:
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, "PREDICTED.json")
        shutil.copyfile(src_path, dest_path)
    except OSError:
        dest_dir = os.path.join(script_dir, "output")
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, "PREDICTED.json")
        shutil.copyfile(src_path, dest_path)

    sys.exit(0)


if __name__ == "__main__":
    main()
