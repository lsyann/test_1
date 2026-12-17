import sys
import resource
import traceback
import contextlib
import io
import json
import builtins
import ast
import os
import sysconfig
import operator
import typing
import types
import importlib
import signal


SAFE_NAMES = ["abs", "all", "any", "ascii", "bin", "bool", "bytearray", "bytes",
              "callable", "chr", "classmethod", "complex", "dict", "divmod",
              "enumerate", "filter", "float", "format", "frozenset", "hasattr",
              "hash", "hex", "int", "isinstance", "issubclass", "iter", "len",
              "list", "map", "max", "min", "next", "object", "oct", "ord", "pow",
              "print", "property", "range", "repr", "reversed", "round", "set",
              "slice", "sorted", "staticmethod", "str", "sum", "super", "tuple",
              "type", "zip", "NotImplemented", "Ellipsis", "__build_class__"]

hidden_dir = []
temp = sysconfig.get_paths()
allowed_keys = ["stdlib", "platstdlib", "purelib", "platlib"]
for key in allowed_keys:
    hidden_dir.append(temp[key])
hidden_dir.append(sys.prefix)
hidden_dir.append(sys.base_prefix)
hidden_dir.append(sys.exec_prefix)
hidden_dir.append(os.path.dirname(os.path.abspath(__file__)))
hidden_dir = [os.path.realpath(elem) for elem in hidden_dir]


def safe_open(allowed_directories):
    def inner_func(file, *args, **kwargs):
        if "opener" in kwargs.keys() or len(args) > 6:
            raise PermissionError(f"opener is forbidden when using open().")
        if type(file) is not str:
            raise TypeError(f"In the sandbox, open takes only string file names: {file}")
        path = os.path.realpath(file)
        for elem in allowed_directories:
            if os.path.commonpath([path, elem]) == elem:
                return open(path, *args, **kwargs)
        raise PermissionError(f"{file} is in a forbidden directory. Allowed directories: {allowed_directories}")
    return inner_func


def is_allowed(name, allowed):
    if name in allowed:
        return True
    for elem in allowed:
        if elem.endswith(".*"):
            base = elem[:-2]
            if name == base or name.startswith(base + "."):
                return True
    return False

def safe_attrgetter(*items):
    for elem in items:
        temp = sum(1 for name in elem.split('.') if name.startswith('_'))
        if temp > 0:
            raise PermissionError(f"attrgetter({items}) is forbidden")
    return operator.attrgetter(*items)

def safe_methodcaller(*items):
    if items[0].startswith("_"):
        raise PermissionError(f"methodcaller({items}) is forbidden")
    return operator.methodcaller(*items)


class cmodule(types.SimpleNamespace):
    def __getattr__(self, name):
        raise AttributeError(f"'{name}' is not available in module '{self._module_name}': it is either hidden by the sandbox (other modules, private names, unsafe helpers) or does not exist")

    def set_name(self, name):
        self._module_name = name


def allowlist(allowed_imports):
    real_import = builtins.__import__

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level != 0 or not is_allowed(name, allowed_imports):
            raise ImportError(f"import of '{name}' is not allowed: {allowed_imports}")
        def copy_module(module_name, seen=[]):
            if module_name in seen:
                return None
            seen.append(module_name)
            try:
                module = importlib.import_module(module_name)
                module_name = module.__name__
                if not is_allowed(module_name, allowed_imports):
                    return None
            except Exception as err:
                return None
            copy = cmodule()
            copy.set_name(module_name)
            methods = vars(module)
            for key in methods.keys():
                if key.startswith("_"):
                    continue
                if key == "attrgetter" and module_name == "operator":
                    setattr(copy, key, safe_attrgetter)
                    continue
                if key == "methodcaller" and module_name == "operator":
                    setattr(copy, key, safe_methodcaller)
                    continue
                if key == 'Formatter' and module_name == 'string':
                    continue
                if key in ('get_type_hints', 'ForwardRef') and module_name == 'typing':
                    continue
                if isinstance(methods[key], types.ModuleType):
                    temp = copy_module(methods[key].__name__, seen)
                    if temp is None:
                        continue
                    setattr(copy, key, temp)
                    continue
                setattr(copy, key, methods[key])
            return copy
        name = name.split('.')[0] if fromlist is None else name
        module = copy_module(name)
        if module is None:
            raise ImportError(f"module {name} not found")
        return module


    allowed = {elem: getattr(builtins, elem) for elem in SAFE_NAMES}
    for elem in builtins.__dict__:
        obj = getattr(builtins, elem)
        if isinstance(obj, type) and issubclass(obj, BaseException):
            allowed[elem] = obj
    allowed["__import__"] = safe_import
    allowed["open"] = safe_open_func
    return allowed


class ForbiddenCode(Exception):
    pass


def check_code(code):
    tree = ast.parse(code)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.alias):
            name = node.name
        else:
            continue
        if name == "__name__" or name == "_":
            continue
        if name.startswith("_"):
            raise ForbiddenCode(f"line {node.lineno}: access to '{name}' is not allowed")


def import_audit(event, arg):
    dangerous = ["subprocess", "os.", "ctypes", "socket.", "shutil", "pty"]
    test = [elem for elem in dangerous if event.startswith(elem)]
    if len(test) != 0:
        raise PermissionError(f"{test[0]} is a forbidden operation.")
    return

def open_audit(allowed_directories):
    def inner_func(event, arg):
        if event == 'open':
            if type(arg[0]) is not str:
                raise TypeError(f"In the sandbox, open takes only string file names: {arg[0]}")
            path = os.path.realpath(arg[0])
            for elem in allowed_directories:
                if os.path.commonpath([path, elem]) == elem:
                    return
            if arg[2] is None:
                raise PermissionError(f"{arg[0]} is in a forbidden directory. Allowed directories: {allowed_directories}")
            write_bits = (os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            for elem in hidden_dir:
                if os.path.commonpath([path, elem]) == elem and arg[2] & os.O_ACCMODE == os.O_RDONLY and arg[2] & write_bits == 0:
                    return
            raise PermissionError(f"{arg[0]} is in a forbidden directory. Allowed directories: {allowed_directories}")
    return inner_func


def handler(a, b):
    sys.__stdout__.write('caca')
    sys.__stdout__.flush()


def error(err, out, output, status):
    frames = traceback.format_exception(err)
    clean_frames = [elem for elem in frames if "<string>" in elem]
    temp1 = frames[-1]
    if len(temp1) > 1000:
        temp1 = temp1[:1000] + "[following output omitted]"
    if len(clean_frames) != 0:
        temp = "".join(clean_frames)
        if len(temp) > 2000:
            temp = "[earlier output omitted]" + temp[-2000:]
        output["stderr"]["error"] = temp + temp1
    else:
        output["stderr"]["error"] = temp1
    output["status"] = status
    output["stderr"]["error_type"] = type(err).__name__
    error_message = str(err)
    if len(error_message) > 2000:
        error_message = error_message[:2000]
    output["stderr"]["error_message"] = error_message


class output_redirect(io.TextIOBase):
    def __init__(self):
        self.text = ""
        self.limit = 5000
        self.len = 0
        self.truncated = False
        self.save = ""

    def write(self, text):
        self.len += len(text)
        if not self.truncated and self.len > self.limit:
            self.truncated = True
        i = 0
        while len(self.text) < self.limit and i < len(text):
            self.text += text[i]
            i += 1
        if self.len >= self.limit and len(text.strip()) > 0:
            self.save = ""
            if len(text) > self.limit / 2:
                self.save = text[len(text) - round(self.limit / 2):]
            else:
                self.save = text
        return len(text)

    def get_text(self):
        if len(self.save.strip()) == 0:
            return self.text
        self.text = self.text[:len(self.text) - len(self.save) - 25]
        self.text += "... string was truncated\n"
        self.text += self.save
        if self.truncated:
            self.text += f"\nthe output was truncated, original length was {self.len}"
        return self.text


def child():
    env = {"__name__": "sandbox"}
    out, output = output_redirect(), {"status": "ok", "stdout": "", "stderr": {}}
    try:
        signal.signal(signal.SIGUSR1, handler)
        sys.addaudithook(open_audit_func)
        sys.addaudithook(import_audit)
        resource.setrlimit(resource.RLIMIT_CPU, (argv["timeout"] * 4, argv["timeout"] * 4 + 10))
        resource.setrlimit(resource.RLIMIT_AS, (argv["memory"] * 1024 * 1024, argv["memory"] * 1024 * 1024))
        while True:
            env["__builtins__"] = allowlist(argv["authorized_imports"])
            line = sys.stdin.readline()
            if not line:
                exit()
            code = json.loads(line)["code"]
            output = {"status": "ok", "stdout": "", "stderr": {}}
            out = output_redirect()
            try:
                check_code(code)
                with contextlib.redirect_stdout(out):
                    exec(code, env)
            except Exception as err:
                error(err, out, output, "error")
            except BaseException as err:
                error(err, out, output, "dead")
                output["output"] = out.get_text()
                print(json.dumps(output), flush=True)
                return
            output["stdout"] = out.get_text()
            print(json.dumps(output), flush=True)
    except Exception as err:
        if not out:
            out = ""
        if not output:
            output = {"status": "dead", "stdout": "", "stderr": {}}
        error(err, out, output, "dead")
        output["stdout"] = out.get_text()
        print(json.dumps(output), flush=True)

if __name__ == "__main__":
    argv = json.loads(sys.argv[1])
    temp = tuple(os.path.realpath(elem) for elem in argv["allowed_directories"])
    open_audit_func = open_audit(temp)
    safe_open_func = safe_open(temp)
    argv["timeout"] = argv["max_execution_time_seconds"]
    argv["memory"] = argv["max_memory_mb"]
    argv.pop("allowed_directories")
    temp, sys.argv = None, None
    child()
