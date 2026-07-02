# Lockstep
An esolang where every integer is a machine that runs your code in concert.

## Usage
requires Python 3.12+
```
python lockstep.py examples/helloworld.lockstep
```

## Execution Model
Integer literals in Lockstep source code aren't constants! Instead, each
integer names a stateful machine. Each machine carries an instruction pointer
and a value. At the start of the program, every machine's value is initialized
to its integer name. Together, they step through the program in parallel, one
instruction at a time. Although the machines all share the same source code,
they are able to take different paths through the code because they start with
unique values. A machine halts if its instruction pointer leaves the code.

When an instruction contains an integer operand, the current value of the
machine named by that operand will be used for the operation. The current value
of a machine is the value it held at the completion of the previous global
step, before any machine is updated by the current global step. For example,
consider the instruction `add 100;`. When a machine runs this instruction, it
won't add 100 to its value directly! The machine will read the value held by
machine 100, and add that value to its own value. Values held by machines that
have halted are frozen and remain accessible to other machines.

Lockstep programs are required to declare one integer `k` as the IO machine,
using the form `[k]`. The IO machine is the only machine capable of performing
IO operations: `get`, `putc`, and `puti`. For non-IO machines, instructions
that perform IO operations are equivalent to no-ops. When the IO machine halts,
the program halts.

## Language
- `[k]` declares the IO machine. This is required at the start of the code.
- `@label` declares a label. Labels are potential jump targets.
- `;` terminates every instruction. Each instruction takes one step to run.
- `#` starts a comment. Comments last until the end of the line.

| Instruction     | Effect                                  |
| --------------- | --------------------------------------- |
| `nop;`          | do nothing                              |
| `inc;`          | increase value by one                   |
| `dec;`          | decrease value by one                   |
| `neg;`          | negate value                            |
| `copy k;`       | set value to k's value                  |
| `add k;`        | increase value by k's value             |
| `sub k;`        | decrease value by k's value             |
| `mul k;`        | multiply value by k's value             |
| `div k;`        | divide value by k's value               |
| `mod k;`        | set value to value modulo k's value     |
| `jmp @label;`   | jump unconditionally                    |
| `jz @label;`    | jump if value is zero                   |
| `jnz @label;`   | jump if value is nonzero                |
| `js @label;`    | jump if value is negative               |
| `jns @label;`   | jump if value is nonnegative            |
| `je k @label;`  | jump if value is equal to k's value     |
| `jne k @label;` | jump if value is not equal to k's value |
| `get;`          | set value to input                      |
| `putc;`         | output value as codepoint               |
| `puti;`         | output value as integer                 |

If a machine performs division or modulo by zero, it halts.

## Example
```lockstep
[0]
add 100;
add 100;
puti;  # outputs 300
```
