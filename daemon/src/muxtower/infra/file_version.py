"""Identify a file and its contents for versioned reads."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class FileVersion:
    path: str
    device: int
    inode: int
    size: int
    modified: int
    changed: int

    @classmethod
    def of(cls, path: str, st: os.stat_result) -> "FileVersion":
        return cls(path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def continues(self, new: "FileVersion") -> bool:
        return self == new or (
            (self.path, self.device, self.inode) == (new.path, new.device, new.inode) and self.size < new.size
        )
