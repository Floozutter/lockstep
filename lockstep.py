"""
lockstep.py - an esolang where every integer is a machine that runs your code in concert
v0.1.0 (2026-06-01)
requires Python 3.12+
"""
__version__ = "0.1.0"

import sys
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from enum import auto, Enum
from functools import cached_property
from pathlib import Path
from typing import assert_never, ClassVar, Self

type Span = tuple[int, int]  # [start, end)

class CompileError(Exception):
    msg: str
    span: Span
    def __init__(self, msg: str, span: Span) -> None:
        super().__init__(f"{msg} at [{span[0]},{span[1]})")
        self.msg = msg
        self.span = span
class LexError(CompileError): pass
class ParseError(CompileError): pass

@dataclass(frozen=True, slots=True)
class Token:
    class Kind(Enum):
        SEMICOLON = auto()
        LEFT_BRACKET = auto()
        RIGHT_BRACKET = auto()
        INTEGER = auto()
        LABEL = auto()
        IDENTIFIER = auto()
    kind: Kind
    span: Span
    @classmethod
    def ize(cls, source: str) -> Iterator[Self]:
        n = len(source)
        i = 0
        while i < n:
            c = source[i]
            if c.isspace():
                i += 1
            elif c == "#":
                i += 1
                while i < n and source[i] != "\n":
                    i += 1
            elif c == ";":
                yield cls(cls.Kind.SEMICOLON, (i, i+1))
                i += 1
            elif c == "[":
                yield cls(cls.Kind.LEFT_BRACKET, (i, i+1))
                i += 1
            elif c == "]":
                yield cls(cls.Kind.RIGHT_BRACKET, (i, i+1))
                i += 1
            elif c == "-" or c.isdecimal():
                j = i + 1
                while j < n and source[j].isdecimal():
                    j += 1
                if c == "-" and j - i <= 1:
                    raise LexError("stray `-` unattached to integer", (i, j))
                yield cls(cls.Kind.INTEGER, (i, j))
                i = j
            elif c == "@":
                j = i + 1
                if j >= n or not cls.is_id_start(source[j]):
                    raise LexError("stray `@` unattached to label name", (i, j))
                j += 1
                while j < n and cls.is_id_cont(source[j]):
                    j += 1
                yield cls(cls.Kind.LABEL, (i, j))
                i = j
            elif cls.is_id_start(c):
                j = i + 1
                while j < n and cls.is_id_cont(source[j]):
                    j += 1
                yield cls(cls.Kind.IDENTIFIER, (i, j))
                i = j
            else:
                raise LexError(f"stray `{c}`", (i, i+1))
    @staticmethod
    def is_id_start(c: str) -> bool:
        return c.isalpha() or c == "_"
    @staticmethod
    def is_id_cont(c: str) -> bool:
        return c.isalnum() or c == "_"

# local arithmetic instructions
@dataclass(frozen=True, slots=True)
class Nop: pass
@dataclass(frozen=True, slots=True)
class Inc: pass
@dataclass(frozen=True, slots=True)
class Dec: pass
@dataclass(frozen=True, slots=True)
class Neg: pass
# coupled arithmetic instructions
@dataclass(frozen=True, slots=True)
class Copy: k: int
@dataclass(frozen=True, slots=True)
class Add: k: int
@dataclass(frozen=True, slots=True)
class Sub: k: int
@dataclass(frozen=True, slots=True)
class Mul: k: int
@dataclass(frozen=True, slots=True)
class Div: k: int
@dataclass(frozen=True, slots=True)
class Mod: k: int
# local control flow instructions
@dataclass(frozen=True, slots=True)
class Jmp: target: int
@dataclass(frozen=True, slots=True)
class Jz: target: int
@dataclass(frozen=True, slots=True)
class Jnz: target: int
@dataclass(frozen=True, slots=True)
class Js: target: int
@dataclass(frozen=True, slots=True)
class Jns: target: int
# coupled control flow instructions
@dataclass(frozen=True, slots=True)
class Je: k: int; target: int
@dataclass(frozen=True, slots=True)
class Jne: k: int; target: int
# IO instructions
@dataclass(frozen=True, slots=True)
class Get: pass
@dataclass(frozen=True, slots=True)
class Putc: pass
@dataclass(frozen=True, slots=True)
class Puti: pass
# unresolved instructions
@dataclass(frozen=True, slots=True)
class RawJmp: label_span: Span
@dataclass(frozen=True, slots=True)
class RawJz: label_span: Span
@dataclass(frozen=True, slots=True)
class RawJnz: label_span: Span
@dataclass(frozen=True, slots=True)
class RawJs: label_span: Span
@dataclass(frozen=True, slots=True)
class RawJns: label_span: Span
@dataclass(frozen=True, slots=True)
class RawJe: k: int; label_span: Span
@dataclass(frozen=True, slots=True)
class RawJne: k: int; label_span: Span

type StableInsn = Nop | Inc | Dec | Neg | Copy | Add | Sub | Mul | Div | Mod | Get | Putc | Puti
type RawInsn = StableInsn | RawJmp | RawJz | RawJnz | RawJs | RawJns | RawJe | RawJne
type Insn =    StableInsn |    Jmp |    Jz |    Jnz |    Js |    Jns |    Je |    Jne

@dataclass(frozen=True)
class Program:
    code: tuple[Insn, ...]
    io: int
    @classmethod
    def parse(cls, source: str, tokens: Sequence[Token]) -> Self:
        n = len(tokens)
        def text(t: Token) -> str:
            return source[t.span[0]:t.span[1]]
        def expect(i: int,  kind: Token.Kind) -> tuple[int, Token]:
            if i >= n:
                raise ParseError(f"expected {kind.name}, reached end", (len(source), len(source)))
            t = tokens[i]
            if t.kind is not kind:
                raise ParseError(f"expected {kind.name}, found {t.kind.name}", t.span)
            return i+1, t
        i = 0
        # parse IO declaration
        i, _ = expect(i, Token.Kind.LEFT_BRACKET)
        i, io_token = expect(i, Token.Kind.INTEGER)
        i, _ = expect(i, Token.Kind.RIGHT_BRACKET)
        io = int(text(io_token))
        # parse instructions
        def insn_nullary(i: int, cls: Callable[[], RawInsn]) -> tuple[int, RawInsn]:
            return i, cls()
        def insn_int(i: int, cls: Callable[[int], RawInsn]) -> tuple[int, RawInsn]:
            i, int_token = expect(i, Token.Kind.INTEGER)
            return i, cls(int(text(int_token)))
        def insn_label(i: int, cls: Callable[[Span], RawInsn]) -> tuple[int, RawInsn]:
            i, label_token = expect(i, Token.Kind.LABEL)
            return i, cls(label_token.span)
        def insn_int_label(i: int, cls: Callable[[int, Span], RawInsn]) -> tuple[int, RawInsn]:
            i, int_token = expect(i, Token.Kind.INTEGER)
            i, label_token = expect(i, Token.Kind.LABEL)
            return i, cls(int(text(int_token)), label_token.span)
        raw_insns: list[RawInsn] = []
        labels: dict[str, int] = {}
        while i < n:
            t = tokens[i]
            if t.kind is Token.Kind.LABEL:
                name = text(t)[1:]
                if name in labels:
                    raise ParseError(f"duplicate label @{name}", t.span)
                labels[name] = len(raw_insns)
                i += 1
                continue
            i, id_token = expect(i, Token.Kind.IDENTIFIER)
            mnemonic = text(id_token)
            match mnemonic:
                # local arithmetic instructions
                case "nop":  i, raw = insn_nullary(i, Nop)
                case "inc":  i, raw = insn_nullary(i, Inc)
                case "dec":  i, raw = insn_nullary(i, Dec)
                case "neg":  i, raw = insn_nullary(i, Neg)
                # coupled arithmetic instructions
                case "copy": i, raw = insn_int(i, Copy)
                case "add":  i, raw = insn_int(i, Add)
                case "sub":  i, raw = insn_int(i, Sub)
                case "mul":  i, raw = insn_int(i, Mul)
                case "div":  i, raw = insn_int(i, Div)
                case "mod":  i, raw = insn_int(i, Mod)
                # local control flow instructions
                case "jmp":  i, raw = insn_label(i, RawJmp)
                case "jz":   i, raw = insn_label(i, RawJz)
                case "jnz":  i, raw = insn_label(i, RawJnz)
                case "js":   i, raw = insn_label(i, RawJs)
                case "jns":  i, raw = insn_label(i, RawJns)
                # coupled control flow instructions
                case "je":   i, raw = insn_int_label(i, RawJe)
                case "jne":  i, raw = insn_int_label(i, RawJne)
                # IO instructions
                case "get":  i, raw = insn_nullary(i, Get)
                case "putc": i, raw = insn_nullary(i, Putc)
                case "puti": i, raw = insn_nullary(i, Puti)
                # no other instructions
                case _:
                    raise ParseError(f"unrecognized instruction `{mnemonic}`", id_token.span)
            raw_insns.append(raw)
            i, _ = expect(i, Token.Kind.SEMICOLON)
        # resolve instructions
        def get_target(label_span: Span) -> int:
            name = source[label_span[0]+1:label_span[1]]
            maybe_target = labels.get(name)
            if maybe_target is None:
                raise ParseError(f"undefined label @{name}", label_span)
            return maybe_target
        def resolve(raw: RawInsn) -> Insn:
            match raw:
                case RawJmp(ls):    return Jmp(get_target(ls))
                case RawJz(ls):     return Jz(get_target(ls))
                case RawJnz(ls):    return Jnz(get_target(ls))
                case RawJs(ls):     return Js(get_target(ls))
                case RawJns(ls):    return Jns(get_target(ls))
                case RawJe(k, ls):  return Je(k, get_target(ls))
                case RawJne(k, ls): return Jne(k, get_target(ls))
                case other:         return other
        insns = tuple(map(resolve, raw_insns))
        return cls(code=insns, io=io)
    def machines(self) -> frozenset[int]:
        ks = {self.io}
        for insn in self.code:
            match insn:
                case Copy(k) | Add(k) | Sub(k) | Mul(k) | Div(k) | Mod(k) | Je(k, _) | Jne(k, _):
                    ks.add(k)
        return frozenset(ks)

@dataclass(frozen=True, slots=True)
class MachineState:
    value: int
    ip: int
    def fall(self) -> Self:
        return replace(self, ip=self.ip+1)
    def fall_with(self, value: int) -> Self:
        return replace(self, value=value, ip=self.ip+1)
    def jump_to(self, ip: int) -> Self:
        return replace(self, ip=ip)

@dataclass(frozen=True, slots=True)
class Halted: pass
@dataclass(frozen=True, slots=True)
class NeedsInput: pass
@dataclass(frozen=True, slots=True)
class Stepped: pass
@dataclass(frozen=True, slots=True)
class SteppedGet: value: int
@dataclass(frozen=True, slots=True)
class SteppedPutc: value: int
@dataclass(frozen=True, slots=True)
class SteppedPuti: value: int

type VMEvent = Halted | NeedsInput | Stepped | SteppedGet | SteppedPutc | SteppedPuti

class VM:
    program: Program
    state: dict[int, MachineState]
    pending_input: int | None
    steps: int
    def __init__(self, program: Program) -> None:
        self.program = program
        self.state = {k: MachineState(k, 0) for k in self.program.machines()}
        self.pending_input = None
        self.steps = 0
    def halted(self, k: int | None = None) -> bool:
        ip = self.state[self.program.io if k is None else k].ip
        return not 0 <= ip < len(self.program.code)
    def needs_input(self) -> bool:
        if self.halted():
            return False
        will_take_input = isinstance(self.program.code[self.state[self.program.io].ip], Get)
        return will_take_input and self.pending_input is None
    def _step_machine(self, k: int) -> tuple[MachineState, VMEvent]:
        m = self.state[k]
        if self.halted(k):
            return m, Halted()
        match self.program.code[m.ip]:
            # local arithmetic instructions
            case Nop():
                return m.fall(), Stepped()
            case Inc():
                return m.fall_with(m.value + 1), Stepped()
            case Dec():
                return m.fall_with(m.value - 1), Stepped()
            case Neg():
                return m.fall_with(-m.value), Stepped()
            # coupled arithmetic instructions
            case Copy(j):
                return m.fall_with(self.state[j].value), Stepped()
            case Add(j):
                return m.fall_with(m.value + self.state[j].value), Stepped()
            case Sub(j):
                return m.fall_with(m.value - self.state[j].value), Stepped()
            case Mul(j):
                return m.fall_with(m.value * self.state[j].value), Stepped()
            case Div(j):
                if self.state[j].value == 0:
                    return m.jump_to(len(self.program.code)), Stepped()
                return m.fall_with(m.value // self.state[j].value), Stepped()
            case Mod(j):
                if self.state[j].value == 0:
                    return m.jump_to(len(self.program.code)), Stepped()
                return m.fall_with(m.value % self.state[j].value), Stepped()
            # local control flow instructions
            case Jmp(target):
                return m.jump_to(target), Stepped()
            case Jz(target):
                if m.value == 0:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            case Jnz(target):
                if m.value != 0:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            case Js(target):
                if m.value < 0:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            case Jns(target):
                if m.value >= 0:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            # coupled control flow instructions
            case Je(j, target):
                if m.value == self.state[j].value:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            case Jne(j, target):
                if m.value != self.state[j].value:
                    return m.jump_to(target), Stepped()
                return m.fall(), Stepped()
            # IO instructions
            case Get():
                if k != self.program.io:
                    return m.fall(), Stepped()
                elif self.pending_input is None:
                    return m, NeedsInput()
                else:
                    return m.fall_with(self.pending_input), SteppedGet(self.pending_input)
            case Putc():
                return m.fall(), (SteppedPutc(m.value) if k == self.program.io else Stepped())
            case Puti():
                return m.fall(), (SteppedPuti(m.value) if k == self.program.io else Stepped())
            # no other instructions
            case other:
                assert_never(other)
    def step(self) -> VMEvent:
        io_m, event = self._step_machine(self.program.io)
        if isinstance(event, Halted | NeedsInput):
            return event
        next_state = {self.program.io: io_m}
        for k in self.state.keys() - {self.program.io}:
            m, _ = self._step_machine(k)
            next_state[k] = m
        self.state |= next_state
        self.steps += 1
        if isinstance(event, SteppedGet):
            self.pending_input = None
        return event

class ConsoleHost:
    @dataclass(frozen=True, slots=True)
    class Stop: pass
    @dataclass(frozen=True, slots=True)
    class Help: pass
    @dataclass(frozen=True, slots=True)
    class NonUnicodeScalar: value: int
    ESCAPES: ClassVar[dict[str, int]] = {
        "0":  ord("\0"),
        "t":  ord("\t"),
        "n":  ord("\n"),
        "r":  ord("\r"),
        "\"": ord("\""),
        "'":  ord("'"),
        "\\": ord("\\"),
    }
    vm: VM
    input_queue: deque[int]
    def __init__(self, vm: VM) -> None:
        self.vm = vm
        self.input_queue = deque()
    def prompt_input(self) -> Stop | None:
        try:
            line = input()
            parsed = tuple(self.parse_input(line))
        except ValueError as err:
            print(f"HOST: {err}", file=sys.stderr)
            return None
        except EOFError:
            return self.Stop()
        for item in parsed:
            match item:
                case self.Stop():
                    return self.Stop()
                case self.Help():
                    print(
                        "HOST: Input Forms:\n"
                        "HOST:   67 -69     integers\n"
                        "HOST:   'abc'      unterminated strings (buffers codepoints)\n"
                        "HOST:   \"abc\"      terminated strings (buffers codepoints then -1)\n"
                        "HOST: Commands:\n"
                        "HOST:   stop       end the session\n"
                        "HOST:   help       show this",
                        file=sys.stderr
                    )
                case int():
                    self.input_queue.append(item)
                case _:
                    assert_never(item)
        return None
    def write_output(self, event: SteppedPutc | SteppedPuti) -> NonUnicodeScalar | None:
        match event:
            case SteppedPutc(c):
                is_scalar = 0 <= c < 0x110000 and not 0xd800 <= c < 0xe000
                s = chr(c) if is_scalar else "\ufffd"  # fallback to replacement char
                print(s, end="")
                if not is_scalar:
                    return self.NonUnicodeScalar(c)
                return None
            case SteppedPuti(i):
                print(i, end="")
                return None
            case _:
                assert_never(event)
    def advance(self) -> Halted | NeedsInput:
        while True:
            event = self.vm.step()
            match event:
                case Halted():
                    return Halted()
                case NeedsInput():
                    if not self.input_queue:
                        return NeedsInput()
                    self.vm.pending_input = self.input_queue.popleft()
                case SteppedPutc() | SteppedPuti():
                    maybe_non = self.write_output(event)
                    if maybe_non is not None:
                        print(f"\nHOST: {maybe_non.value} is not a Unicode scalar", file=sys.stderr)
    def run(self) -> Halted | Stop:
        outcome: Halted | ConsoleHost.Stop | None = None
        while outcome is None:
            event = self.advance()
            match event:
                case Halted():
                    outcome = Halted()
                case NeedsInput():
                    maybe_stop = self.prompt_input()
                    if maybe_stop is not None:
                        outcome = self.Stop()
                case _:
                    assert_never(event)
        if self.input_queue:
            unused_input = " ".join(map(str, self.input_queue))
            print(f"\nHOST: unused input [{unused_input}]", file=sys.stderr)
        return outcome
    @staticmethod
    def parse_input(line: str) -> Iterator[int | Stop | Help]:
        n = len(line)
        i = 0
        while i < n:
            c = line[i]
            if c.isspace():
                i += 1
            elif c == "'" or c == "\"":
                i += 1  # consume opening quote
                while i < n and line[i] != c:
                    if line[i] == "\\":
                        i += 1
                        if i >= n:
                            raise ValueError("stray `\\` unattached to escape specifier")
                        if line[i] not in ConsoleHost.ESCAPES:
                            raise ValueError(f"unrecognized escape sequence `\\{line[i]}`")
                        yield ConsoleHost.ESCAPES[line[i]]
                    else:
                        yield ord(line[i])
                    i += 1
                if i >= n:
                    raise ValueError(f"missing closing quote `{c}`")
                i += 1  # consume closing quote
                if c == "\"":
                    yield -1  # double-quoted strings are terminated by -1
            elif c == "-" or c.isdecimal():
                j = i + 1
                while j < n and line[j].isdecimal():
                    j += 1
                if c == "-" and j - i <= 1:
                    raise ValueError("stray `-` unattached to integer")
                if j < n and not line[j].isspace() and line[j] not in "\"'":
                    raise ValueError(f"unexpected character `{line[j]}` in integer")
                yield int(line[i:j])
                i = j
            else:
                j = i + 1
                while j < n and not line[j].isspace() and line[j] not in "\"'":
                    j += 1
                lowercased = line[i:j].lower()
                if lowercased == "stop":
                    yield ConsoleHost.Stop()
                    return
                elif lowercased == "help":
                    yield ConsoleHost.Help()
                else:
                    raise ValueError(f"unrecognized input `{line[i:j]}` (try `help`)")
                i = j

@dataclass(frozen=True)
class SourceBlamer:
    name: str
    source: str
    @cached_property
    def line_starts(self) -> tuple[int, ...]:
        return (0,) + tuple(i + 1 for i, c in enumerate(self.source) if c == "\n")
    def line_col(self, offset: int) -> tuple[int, int]:
        line_index = bisect_right(self.line_starts, offset) - 1
        return line_index, offset - self.line_starts[line_index]
    def line_text(self, line_index: int) -> str:
        i = self.line_starts[line_index]
        j = (
            self.line_starts[line_index + 1] - 1
            if line_index + 1 < len(self.line_starts)
            else len(self.source)
        )
        return self.source[i:j]
    def format_error(self, err: CompileError, *, tabsize: int) -> str:
        line, raw_col = self.line_col(err.span[0])
        raw_line_text = self.line_text(line)
        raw_col_end = min(err.span[1] - self.line_starts[line], len(raw_line_text))
        line_text = raw_line_text.expandtabs(tabsize)
        col = self.expandtabs_col(raw_line_text, raw_col, tabsize)
        col_end = self.expandtabs_col(raw_line_text, raw_col_end, tabsize)
        line_no = str(line + 1)
        underline = " "*col + "^"*max(col_end-col, 1)
        return (
            f"{self.name}:{line_no}:{col+1}: {type(err).__name__}: {err.msg}\n"
            f"  {line_no} | {line_text}\n"
            f"  {' '*len(line_no)} | {underline}"
        )
    @staticmethod
    def expandtabs_col(line_text: str, col: int, tabsize: int) -> int:
        i = 0
        for c in line_text[:col]:
            i += tabsize - (i % tabsize) if c == "\t" else 1
        return i

def parse_args() -> Path:
    parser = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path, help="path to source file")
    args = parser.parse_args()
    return args.file

def main(file: Path) -> ConsoleHost | Exception:
    # read source from file
    try:
        source = file.read_text(encoding="utf-8")
    except OSError as err:
        print(f"couldn't read `{file}`:", file=sys.stderr)
        print(f"{type(err).__name__}: {err}", file=sys.stderr)
        return err
    except UnicodeDecodeError as err:
        print(f"couldn't decode `{file}`:", file=sys.stderr)
        print(f"{type(err).__name__}: {err}", file=sys.stderr)
        return err
    # compile program
    try:
        tokens = tuple(Token.ize(source))
        program = Program.parse(source, tokens)
    except CompileError as err:
        blamer = SourceBlamer(file.name, source)
        print(blamer.format_error(err, tabsize=4), file=sys.stderr)
        return err
    # initialize VM and host with interactive console interface
    vm = VM(program)
    host = ConsoleHost(vm)
    host.run()
    return host

if __name__ == "__main__":
    result = main(parse_args())
    # exit unless launched with interactive mode
    if not sys.flags.interactive:
        sys.exit(0 if isinstance(result, ConsoleHost) else 1)
    # bind `host` for inspection
    host = result if isinstance(result, ConsoleHost) else None
