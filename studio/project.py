"""Загрузка проектов с сохранением исходных файлов и кодировок."""

import codecs
import io
import stat
import tokenize
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile


MAX_UPLOAD = 48 * 1024 * 1024
MAX_CONTENT = 96 * 1024 * 1024
MAX_FILES = 4000
MAX_SOURCE = 4 * 1024 * 1024


class ProjectError(ValueError):
    """Ошибка, которую можно показать в интерфейсе."""


def project_path(raw):
    path = raw.replace("\\", "/")
    parts = path.split("/")
    if any(not part or part in {".", ".."} or part.endswith((".", " "))
           or any(ord(char) < 32 or char in ':*?"<>|' for char in part)
           or PurePosixPath(part).is_reserved() for part in parts):
        raise ProjectError("В проекте обнаружен недопустимый путь.")
    return path


def collect_files(items):
    files = {}
    seen = set()
    size = 0
    for raw, data in items:
        path = project_path(raw)
        if {".git", "__pycache__", ".venv", "node_modules", "__MACOSX"}.intersection(path.split("/")):
            continue
        folded = path.casefold()
        if folded in seen:
            raise ProjectError(f"Два файла имеют одинаковый путь: {path}")
        seen.add(folded)
        size += len(data)
        if len(seen) > MAX_FILES or size > MAX_CONTENT:
            raise ProjectError("Распакованный проект превышает 96 МБ или 4 000 файлов.")
        files[path] = data
    if any("/".join(parts[:index]) in seen
           for path in seen for parts in [path.split("/")] for index in range(1, len(parts))):
        raise ProjectError("Имя файла совпадает с путём каталога.")
    if not any(path.lower().endswith(".py") for path in files):
        raise ProjectError("В проекте нет доступных файлов Python. Экспортируйте исходники в папку или ZIP.")
    return files


def read_archive(data, name):
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_CONTENT:
                raise ProjectError("Распакованный проект превышает 96 МБ или 4 000 файлов.")
            if any(stat.S_ISLNK(entry.external_attr >> 16) for entry in entries):
                raise ProjectError("Архив содержит символические ссылки. Загрузите папку с исходниками.")
            if any(entry.flag_bits & 1 for entry in entries):
                raise ProjectError("Архив защищён паролем. Загрузите распакованную папку.")
            return collect_files((entry.filename, archive.read(entry)) for entry in entries)
    except (BadZipFile, NotImplementedError, RuntimeError) as error:
        if name.lower().endswith(".gs"):
            message = "Этот контейнер .gs не открывается как ZIP. Экспортируйте исходники из Global Scripter и загрузите папку или ZIP."
        else:
            message = "Не удалось открыть ZIP. Проверьте архив или загрузите папку с исходниками."
        raise ProjectError(message) from error


def decode_source(data):
    if len(data) > MAX_SOURCE:
        raise ValueError("Исходник превышает 4 МБ.")
    encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    codecs.lookup(encoding)
    return data.decode(encoding), encoding
