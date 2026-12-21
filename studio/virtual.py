"""Ограниченная модель выражений ControlScript. Исходники проекта остаются данными."""

import ast
import operator
from dataclasses import dataclass

from .analyze import dotted, resolve_alias
from .equipment import local_path


@dataclass(frozen=True)
class Ref:
    key: str


class Unsupported(Exception):
    pass


class Limit(Exception):
    pass


class Flow(Exception):
    pass


def scalar(value):
    if (value is None or type(value) is bool or
            type(value) in (float, int) and abs(value) <= 10**12 or
            type(value) is str and len(value) <= 512):
        return value
    raise Unsupported("Сложное или слишком большое значение.")


def compact(value, depth=0):
    if depth > 3:
        raise Unsupported("Слишком глубокая структура данных.")
    if isinstance(value, Ref):
        return value.key
    if isinstance(value, (tuple, list)) and len(value) <= 32:
        return [compact(x, depth + 1) for x in value]
    if isinstance(value, dict) and len(value) <= 16:
        return {str(scalar(k)): compact(v, depth + 1) for k, v in value.items()}
    return scalar(value)


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
CHECKS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
          ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b,
          ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
CONVERT = {"int": int, "float": float, "str": str, "bool": bool, "abs": abs, "round": round}


def arithmetic(op, a, b):
    if isinstance(op, ast.Add) and type(a) is type(b) is str:
        return scalar(a + b)
    if type(a) not in (int, float) or type(b) not in (int, float) or type(op) not in OPS:
        raise Unsupported("Эта арифметическая операция не моделируется.")
    return scalar(OPS[type(op)](a, b))


class Rules:
    """Читает узлы AST только из списка поддерживаемых конструкций."""

    def step(self, path, node):
        self.site = (path, node.lineno)
        self.budget -= 1
        if self.budget < 0:
            raise Limit("Достигнут предел шагов. Сократите интервал или сбросьте стенд.")

    def resolve(self, path, name, env):
        if name in env:
            return env[name]
        ref = self.bindings.get((path, name))
        if ref:
            return ref
        module = self.project.modules[path]
        if name in module.values:
            value = module.values[name]
            if isinstance(value, (list, tuple)) and len(value) <= 256:
                return [scalar(v) for v in value]
            return scalar(value)
        raise Unsupported(f"Значение {name} не определено на стенде.")

    def expr(self, path, node, env):
        self.step(path, node)

        def read(n):
            return self.expr(path, n, env)

        if isinstance(node, ast.Name):
            return self.resolve(path, node.id, env)
        if isinstance(node, ast.Attribute):
            name = dotted(node)
            if name.split(".")[0] not in env and (path, name) in self.bindings and ast.unparse(node) == name:
                return self.bindings[path, name]
            if node.attr == "ID":
                ref = read(node.value)
                number = self.devices.get(ref.key, {}).get("number") if isinstance(ref, Ref) else None
                if number and str(number).isdecimal():
                    return int(number)
            raise Unsupported(f"Свойство {name} не определено на стенде.")
        if isinstance(node, ast.Constant):
            return scalar(node.value)
        if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) <= 256:
            return [read(n) for n in node.elts]
        if isinstance(node, ast.Dict) and len(node.keys) <= 16 and None not in node.keys:
            return {scalar(read(k)): read(v) for k, v in zip(node.keys, node.values)}
        if isinstance(node, ast.Subscript):
            items, key = read(node.value), scalar(read(node.slice))
            if isinstance(items, (list, dict, str)):
                return items[key]
        if isinstance(node, ast.UnaryOp):
            value = read(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if type(value) in (float, int) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            return arithmetic(node.op, read(node.left), read(node.right))
        if isinstance(node, ast.Compare):
            left = read(node.left)
            for op, second in zip(node.ops, node.comparators):
                right = read(second)
                if type(op) not in CHECKS:
                    raise Unsupported("Неизвестный вид сравнения.")
                if isinstance(left, (list, dict)) or isinstance(right, (list, dict)):
                    compact(left)
                    compact(right)
                if not CHECKS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            for part in node.values:
                value = read(part)
                if bool(value) == isinstance(node.op, ast.Or):
                    break
            return value
        if isinstance(node, ast.IfExp):
            return read(node.body if read(node.test) else node.orelse)
        if isinstance(node, ast.Call) and all(kw.arg for kw in node.keywords):
            values = [read(a) for a in node.args]
            options = {kw.arg: read(kw.value) for kw in node.keywords}
            self.site = path, node.lineno
            return self.call(path, node, env, values, options)
        raise Unsupported(f"Пропущено выражение {type(node).__name__}.")

    def call(self, path, node, env, args, kwargs):
        name = dotted(node.func)
        root = name.split(".")[0]
        if not name:
            raise Unsupported("Вычисляемый вызов не моделируется.")
        if isinstance(node.func, ast.Attribute) and (root in env or (path, root) in self.bindings
                                                    or (path, dotted(node.func.value)) in self.bindings):
            target = self.expr(path, node.func.value, env)
            self.site = path, node.lineno
            if isinstance(target, Ref):
                return self.operation(target, node.func.attr, args, kwargs, node)
            if isinstance(target, dict) and node.func.attr == "get" and len(args) in (1, 2):
                return target.get(*args)
            if type(target) is str and node.func.attr in {"lower", "upper", "strip"} and not args:
                return {"lower": str.lower, "upper": str.upper, "strip": str.strip}[node.func.attr](target)
        if root in env:
            raise Unsupported(f"Неизвестный вызов {name}.")
        if not self.index.writes[path][name] and not kwargs:
            if name == "print":
                self.record("debug", "Печать в консоль пропущена.")
                return None
            if name == "range" and 1 <= len(args) <= 3 and all(type(x) is int for x in args):
                return range(*args)
            if name == "len" and len(args) == 1:
                return len(args[0])
            if name in CONVERT and len(args) == 1:
                return scalar(CONVERT[name](scalar(args[0])))
            if name in ("min", "max") and len(args) >= 2:
                return (min if name == "min" else max)(scalar(v) for v in args)
        full = resolve_alias(name, self.project.modules[path].aliases)
        prefix, _, symbol = full.rpartition(".")
        dest = local_path(self.project.modules, path, prefix) if prefix else path
        fn = self.index.functions.get((dest, symbol))
        if fn and not fn.decorator_list:
            return self.invoke(dest, fn, args, kwargs)
        raise Unsupported(f"Вызов {name} не раскрыт. Внешние библиотеки не запускаются.")

    def invoke(self, path, fn, args, kwargs=None):
        self.step(path, fn)
        if fn in self.stack or len(self.stack) >= 12:
            raise Unsupported("Рекурсивный вызов или слишком длинная цепочка.")
        if self.index.writes[path][fn.name] != 1:
            raise Unsupported("Имя обработчика неоднозначно.")
        params = [p.arg for p in fn.args.posonlyargs + fn.args.args]
        local = dict(zip(params, args))
        if (fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg or len(args) > len(params)
                or set(local).intersection(kwargs or {})):
            raise Unsupported("Неподдерживаемые параметры обработчика.")
        local.update(kwargs or {})
        for key, default in zip(params[len(params) - len(fn.args.defaults):], fn.args.defaults):
            if key not in local and isinstance(default, ast.Constant):
                local[key] = scalar(default.value)
        if set(local) != set(params):
            raise Unsupported(f"Не совпадают параметры обработчика {fn.name}.")
        self.stack.append(fn)
        try:
            self.block(path, fn.body, local)
        except Flow as flow:
            if flow.args[0] == "return":
                return flow.args[1]
            raise
        finally:
            self.stack.pop()

    def block(self, path, body, env):
        def read(n):
            return self.expr(path, n, env)

        for stmt in body:
            self.step(path, stmt)
            if isinstance(stmt, ast.Pass):
                continue
            if isinstance(stmt, ast.Expr):
                read(stmt.value)
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                env[stmt.targets[0].id] = read(stmt.value)
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                env[stmt.target.id] = arithmetic(stmt.op, env[stmt.target.id], read(stmt.value))
            elif isinstance(stmt, ast.If):
                yes = bool(read(stmt.test))
                self.branch(stmt, env)
                self.record("branch", "Условие выполнено" if yes else "Условие не выполнено", (path, stmt.lineno))
                self.block(path, stmt.body if yes else stmt.orelse, env)
            elif isinstance(stmt, (ast.For, ast.While)):
                seq = read(stmt.iter) if isinstance(stmt, ast.For) else None
                if isinstance(stmt, ast.For) and (not isinstance(seq, (list, range)) or not isinstance(stmt.target, ast.Name)):
                    raise Unsupported("Неизвестная последовательность цикла.")
                count = 0
                while (count < len(seq) if seq is not None else read(stmt.test)):
                    if count >= 256:
                        self.site = path, stmt.lineno
                        raise Unsupported("Цикл остановлен после 256 повторений.")
                    if seq is not None:
                        env[stmt.target.id] = seq[count]
                    count += 1
                    try:
                        self.block(path, stmt.body, env)
                    except Flow as flow:
                        if flow.args[0] == "break":
                            break
                        if flow.args[0] != "continue":
                            raise
                else:
                    self.block(path, stmt.orelse, env)
                self.record("branch", f"Цикл · повторений {count}", (path, stmt.lineno))
            elif isinstance(stmt, ast.Return):
                raise Flow("return", read(stmt.value) if stmt.value is not None else None)
            elif isinstance(stmt, (ast.Break, ast.Continue)):
                raise Flow("break" if isinstance(stmt, ast.Break) else "continue")
            else:
                raise Unsupported(f"Конструкция {type(stmt).__name__} требует проверки вручную.")
