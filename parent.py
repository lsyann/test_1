import subprocess
import select
import signal
import json
import os
import re
from pathlib import Path
from typing import List
from pydantic import BaseModel, ConfigDict, Field, field_validator
import sys


def dead(kind, message):
    message += " The sandbox was reset: all variables, imports and definitions from earlier runs are lost."
    return json.dumps({"status": "dead", "output": "",
                       "stderr": {"error": f"{kind}: {message}",
                                  "error_type": kind, "error_message": message}})


IMPORT_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*(\.\*)?$")

class SandboxConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    authorized_imports: List[str] = Field(default_factory=lambda: [
        "math", "math.*",
        "collections", "collections.*",
        "itertools", "re", "json",
        "typing", "typing.*",
        "functools", "operator",
        "heapq", "bisect", "copy",
        "string", "random",
        "datetime", "datetime.*",
        "array", "cmath",])

    allowed_directories: List[str] = Field(default_factory=lambda: [
        "/testbed", "/tmp/agent"])

    max_execution_time_seconds: int = Field(default=1, gt=0)
    max_memory_mb: int = Field(default=512, gt=0)

    @field_validator("authorized_imports")
    @classmethod
    def check_imports(cls, value: List[str]) -> List[str]:
        for entry in value:
            if not IMPORT_PATTERN.match(entry):
                raise ValueError(f"invalid import pattern: {entry!r}")
        return value

    @field_validator("allowed_directories")
    @classmethod
    def check_directories(cls, value: List[str]) -> List[str]:
        for entry in value:
            if not os.path.isabs(entry):
                raise ValueError(f"allowed directory must be an absolute path: {entry!r}")
        return value

    @classmethod
    def from_file(cls, path: str) -> "SandboxConfig":
        return cls.model_validate_json(Path(path).read_text())

class Sandbox:
    def __init__(self, file=None):
        self.child: subprocess.Popen = None
        if file is None:
            self.conf = SandboxConfig()
        else:
            self.conf = SandboxConfig.from_file(file)


    def raise_child(self):
        self.child = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "child.py"),
                                       self.conf.model_dump_json()],
                                      stdout=subprocess.PIPE,
                                      stdin=subprocess.PIPE,
                                      text=True,
                                      env={})
    
    def reset_child(self):
        try:
            self.child.kill()
            self.child.wait()
            self.child = None
        except Exception as err:
            print(err)


    def run(self, code: str) -> str:
        if self.child is None or self.child.poll() is not None:
            self.raise_child()
        try:
            self.child.stdin.write(json.dumps({"code":code}) + "\n")
            self.child.stdin.flush()
            timeout = select.poll()
            timeout.register(self.child.stdout)
            if len(timeout.poll(1000 * self.conf.max_execution_time_seconds)) == 0:
                self.child.send_signal(signal.SIGUSR1)
                print(self.child.stdout.readline())
                self.reset_child()
                return dead("TimeoutError", f"The code ran for more than {self.conf.max_execution_time_seconds} seconds and was stopped. No output was kept.")
            line = self.child.stdout.readline()
            if line == "":
                self.child.wait()
                sig = self.child.returncode
                self.reset_child()
                how = f"was killed by signal {signal.Signals(-sig).name}" if sig < 0 else f"exited with code {sig}"
                return dead("SandboxCrashed", f"The sandbox process {how}.")
            try:
                output = json.loads(line)
            except Exception as err:
                self.reset_child()
                return dead("SandboxProtocolError", "The sandbox sent an invalid reply.")
            if output["status"] == "dead":
                self.reset_child()
            return line
        except Exception as err:
            self.reset_child()
            return dead("SandboxError", f"Internal sandbox problem ({type(err).__name__}: {err}).")

def tester():

    print(json.loads(Sandbox().conf))
if __name__ == "__main__":
    sd = Sandbox()
    print(sd.run("raise ZeroDivisionError"))
    print(sd.run("print('testidk')"))
    print(sd.run("print(a)"))
    print(sd.run("a = 'a' * 10**9"))
    print(sd.run("for i in range(10000):\n    print('asdf' * 1000);print('alive')"))
    print(sd.run("print('asdf')"))
    print(sd.run("pass"))
    print(sd.run("exit()"))
    print(sd.run("x = 1/x00"))
    print(sd.run("raise KeyboardInterrupt"))
    print(sd.run("import os\nos._exit"))
    print(sd.run("for _ in range(1):\n    print(123)"))
    print(sd.run("with open('child.py', 'r'):\n    pass"))
    print(sd.run("from collections import _sys"))
    print(sd.run("open('child.py', 'r', encoding='utf-8')"))
    print(sd.run("import typing\nprint(typing.sys.argv)"))
    print(sd.run("import collections.abc\ncollections.abc.Mapping"))
    print(sd.run("import collections.abcd\ncollections.abc<F7><F7>d.Mapping"))
    print(sd.run("import operator\nprint(operator.attrgetter('__globals__')(open))"))
    print(sd.run("import operator\nprint(operator.attrgetter('__globals__')(open))"))
    print(sd.run("import string\nstring.Formatter().get_field('0.__class__', [5], {})"))
    print(sd.run("import typing"))
    print(sd.run("for _ in range(3):\n    print('asdf')"))
    print(sd.run("while True: pass"))
