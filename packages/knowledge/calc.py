"""SLAB's calculator: exact arithmetic for questions like "what is 2x6" or "15% of 80".

A small model can't do arithmetic reliably, so chat routes plain math here (like a person
reaching for a calculator) and the answer is always right. Safe: parses with `ast`, allows only
numbers and + - * / // % ** and parentheses, caps sizes. Anything else returns None.
"""
from __future__ import annotations

import ast
import math
import operator
import re

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
WORDS = [(r'\bmultiplied by\b|\btimes\b', '*'), (r'\bdivided by\b|\bover\b', '/'), (r'\bplus\b|\badded to\b', '+'),
         (r'\bminus\b|\bsubtract(?:ed)?\b', '-'), (r'\bto the power of\b|\braised to\b', '**'),
         (r'(?<=\d)\s*[x×]\s*(?=[\d(])', '*'), (r'÷', '/'), (r'\^', '**'), (r'−', '-')]
ASK = re.compile(r'^\s*(?:hey\s+|hi\s+)?(?:slab[,:]?\s*)?(?:what\s*(?:is|\'s)|whats|calculate|compute|solve|'
                 r'how much is|can you (?:calculate|work out|do)|work out)?\s*(.+?)\s*[?.!=]*\s*$', re.I)
PCT = re.compile(r'^([\d.,]+)\s*%\s*of\s*([\d.,]+)$', re.I)
SQRT = re.compile(r'^(?:the\s+)?square root of\s*([\d.,]+)$', re.I)
EXPR = re.compile(r'^[\d\s.+\-*/%()]+$')


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 64 or abs(a) > 1e6):
            raise ValueError('too big')
        return OPS[type(node.op)](a, b)
    raise ValueError('not arithmetic')


def fmt(v) -> str:
    if isinstance(v, float):
        if math.isinf(v) or math.isnan(v):
            raise ValueError('not finite')
        if v.is_integer() and abs(v) < 1e15:
            v = int(v)
        else:
            return f'{v:,.6f}'.rstrip('0').rstrip('.')
    return f'{v:,}'


def pretty(expr: str) -> str:
    return re.sub(r'\s+', ' ', expr.replace('**', '^').replace('*', ' × ').replace('/', ' ÷ ')
                  .replace('+', ' + ').replace(' - ', ' − ')).strip()


def calc(question: str) -> str | None:
    """'what is 2x6' -> '2 × 6 = 12'. None when the question isn't plain arithmetic."""
    m = ASK.match(question.strip())
    if not m:
        return None
    body = m.group(1).strip().lower().replace(',', '')
    if (p := PCT.match(body)):
        a, b = float(p.group(1)), float(p.group(2))
        return f'{fmt(a)}% of {fmt(b)} = {fmt(a / 100 * b)}'
    if (s := SQRT.match(body)):
        v = float(s.group(1))
        return f'√{fmt(v)} = {fmt(math.sqrt(v))}'
    for pat, rep in WORDS:
        body = re.sub(pat, f' {rep} ', body)
    body = re.sub(r'\s+', ' ', body).strip()
    if not EXPR.match(body) or not re.search(r'\d', body) or not re.search(r'[+\-*/%]', body) or len(body) > 80:
        return None
    try:
        v = _eval(ast.parse(body, mode='eval'))
        return f'{pretty(body)} = {fmt(v)}'
    except ZeroDivisionError:
        return "You can't divide by zero — even a brain on Solana can't do that one."
    except (ValueError, SyntaxError, TypeError, OverflowError):
        return None
