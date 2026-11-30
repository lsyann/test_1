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

    timeout: int = Field(default=30, gt=0)
    memory: int = Field(default=512, gt=0)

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
    def __init__(self):
        self.child: subprocess.Popen = None
        self.conf = SandboxConfig()

    def raise_child(self):
        self.child = subprocess.Popen([sys.executable, "child.py",
                                       str(self.conf.timeout),
                                       str(self.conf.memory)],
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
            if len(timeout.poll(1000 * int(self.timeout))) == 0:
                self.reset_child()
                return "process timeout"
            line = self.child.stdout.readline()
            if line == "":
                self.child.wait()
                sig = self.child.returncode
                self.reset_child()
                try:
                    return signal.Signals(-sig).name
                except Exception as err:
                    return f"exit code: {sig}, the child was reset"
            try:
                output = json.loads(line)
            except Exception as err:
                self.reset_child()
                return "problem with child"
            if output["status"] == "dead":
                self.reset_child()
            return line
        except Exception as err:
            return f"problem with sandbox: {err}"

RESET = "problem with child, the child was reset"
TIMEOUT = "process timeout"
def tester():

    print(Sandbox().conf.timeout)
    print(SandboxConfig().memory)
if __name__ == "__main__":
    tester()
    exit()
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
