"""Build the development application resources beside an unmodified ESR runtime."""
import argparse
import configparser
import io
import os
from pathlib import Path
import struct
import zipfile

from overlay import ASSETS, HOME_RESOURCES, MODULES, PIN, notebook_panel, toolbar, window_head, window_resources


def read_omni(path):
    data = path.read_bytes()
    # Mozilla's optimized ZIP places the central directory before the entries.
    # Give zipfile a conventional directory at EOF without changing local offsets.
    if data[4:8] == b"PK\x01\x02":
        end = bytearray(data[-22:])
        if end[:4] != b"PK\x05\x06":
            raise ValueError("Formato de omni.ja desconocido")
        size, offset = struct.unpack_from("<II", end, 12)
        struct.pack_into("<I", end, 16, len(data))
        data += data[offset:offset + size] + end
    return zipfile.ZipFile(io.BytesIO(data))


def write_resource(archive, name, data):
    # ZipInfo's fixed epoch keeps checkout and build times out of the archive.
    archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=2)


def prepare(bundle, output):
    resources = bundle / "Contents/Resources"
    app = configparser.ConfigParser(interpolation=None, strict=False)
    app.optionxform = str
    app.read(resources / "application.ini")
    if app["App"]["Version"] != PIN["version"].removesuffix("esr"):
        raise ValueError("Se requiere Firefox ESR " + PIN["version"])
    output.mkdir(parents=True, exist_ok=True)
    app["App"].update(Name="Skeu", CodeName="Skeu Browser", Vendor="Skeu", RemotingName="skeu")
    for section in ["AppUpdate", "Crash Reporter"]:
        app.remove_section(section)
    folder = "chrome/browser/content/browser/"
    window_files = window_resources()
    managed = {folder + "skeu/" + name for name in (*window_files, *HOME_RESOURCES)}
    managed.update("modules/" + name for name in MODULES)
    with read_omni(resources / "browser/omni.ja") as original, zipfile.ZipFile(
        output / "omni.ja.tmp", "w"
    ) as patched:
        for name in original.namelist():
            if name in managed:
                continue
            data = original.read(name)
            if name == folder + "browser.xhtml":
                data = toolbar(notebook_panel(window_head(data.decode()))).encode()
            elif name.endswith("/branding/brand.ftl"):
                data = (ASSETS / "brand.ftl").read_bytes()
            write_resource(patched, name, data)
        for name in window_files:
            write_resource(patched, folder + "skeu/" + name, (ASSETS / name).read_bytes())
        for name in MODULES:
            write_resource(patched, "modules/" + name, (ASSETS / name).read_bytes())
    os.replace(output / "omni.ja.tmp", output / "omni.ja")
    with (output / "application.ini").open("w") as stream:
        app.write(stream, space_around_delimiters=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firefox_app", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.firefox_app, args.output)
