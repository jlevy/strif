from importlib.metadata import PackageNotFoundError, version

from strif.atomic_var import AtomicVar
from strif.mkdir_lock import (
    DEFAULT_LOCK_POLL_INTERVAL_S,
    DEFAULT_LOCK_TIMEOUT_S,
    LOCK_OWNER_FILE_NAME,
    LockTimeoutError,
    MkdirLock,
    acquire_mkdir_lock,
    mkdir_lock,
    release_mkdir_lock,
)
from strif.strif import (
    DEV_NULL,
    Hash,
    HashAlgorithm,
    abbrev_list,
    abbrev_str,
    atomic_output_file,
    atomic_write_bytes,
    atomic_write_text,
    base36_encode,
    chmod_native,
    clean_alphanum,
    clean_alphanum_hash,
    copy_to_backup,
    copyfile_atomic,
    copytree_atomic,
    ensure_bytes,
    ensure_str,
    file_mtime_hash,
    format_iso_timestamp,
    hash_file,
    hash_string,
    is_quotable,
    is_truthy,
    iso_timestamp,
    lenb,
    make_parent_dirs,
    move_file,
    move_to_backup,
    new_timestamped_uid,
    new_uid,
    quote_if_needed,
    rmtree_or_file,
    single_line,
    temp_output_dir,
    temp_output_file,
)
from strif.string_replace import Insertion, Replacement, insert_multiple, replace_multiple
from strif.string_template import StringTemplate

__all__ = (
    "__version__",
    # atomic_var.py
    "AtomicVar",
    # mkdir_lock.py
    "DEFAULT_LOCK_TIMEOUT_S",
    "DEFAULT_LOCK_POLL_INTERVAL_S",
    "LOCK_OWNER_FILE_NAME",
    "LockTimeoutError",
    "MkdirLock",
    "acquire_mkdir_lock",
    "release_mkdir_lock",
    "mkdir_lock",
    # strif.py
    "DEV_NULL",
    "iso_timestamp",
    "format_iso_timestamp",
    "new_uid",
    "new_timestamped_uid",
    "clean_alphanum",
    "clean_alphanum_hash",
    "file_mtime_hash",
    "base36_encode",
    "HashAlgorithm",
    "Hash",
    "hash_string",
    "hash_file",
    "abbrev_str",
    "abbrev_list",
    "single_line",
    "is_quotable",
    "quote_if_needed",
    "is_truthy",
    "move_to_backup",
    "copy_to_backup",
    "move_file",
    "make_parent_dirs",
    "atomic_output_file",
    "atomic_write_text",
    "atomic_write_bytes",
    "temp_output_file",
    "temp_output_dir",
    "copyfile_atomic",
    "copytree_atomic",
    "rmtree_or_file",
    "chmod_native",
    "lenb",
    "ensure_str",
    "ensure_bytes",
    # string_replace.py
    "Insertion",
    "Replacement",
    "insert_multiple",
    "replace_multiple",
    # string_template.py
    "StringTemplate",
)

try:
    __version__ = version("strif")
except PackageNotFoundError:
    # Running from a source tree that isn't installed.
    __version__ = "0.0.0.dev0"
