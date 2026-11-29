"""
Optional declaration sanitizer, for rich-text contexts.

This module is independent from the parsing API: nothing here changes the
behavior of :func:`tinycss2.parse_blocks_contents` and friends.

.. code-block:: python

    import tinycss2

    result = tinycss2.sanitize_declarations(
        user_style_attribute,
        allowed_properties={'color', 'font-size', 'width'},
        allowed_functions={'calc', 'min', 'max'},
        max_expanded_tokens=500,
    )
    safe_style_attribute = result.serialize()

Custom properties (``--*``) are resolved and substituted *within this input
only*: no page, environment or external stylesheet is ever consulted, and
custom property definitions themselves never appear in the output.

"""

from webencodings import ascii_lower

from .ast import Declaration, FunctionBlock
from .parser import parse_blocks_contents


def _ascii_lower(value):
    try:
        return ascii_lower(value)
    except UnicodeEncodeError:
        return value


class DroppedDeclaration:
    """A declaration (or other item) removed by :func:`sanitize_declarations`.

    .. attribute:: name

        The property name of the dropped declaration, as a Unicode string,
        or ``None`` when the dropped item was not a declaration
        (at-rule, qualified rule or parse error).

    .. attribute:: reason

        Machine-readable string, one of:

        * ``'parse-error'``: syntax error in the source or in the final
          token tree (bad string, bad URL, …).
        * ``'not-a-declaration'``: at-rule or qualified rule in the input.
        * ``'custom-property'``: custom property definition, never kept.
        * ``'property-not-allowed'``: property not in ``allowed_properties``.
        * ``'undefined-variable'``: ``var()`` references a custom property
          that is not defined in this input, without a valid fallback.
        * ``'variable-cycle'``: cyclic custom property dependency,
          without a valid fallback.
        * ``'invalid-var-syntax'``: malformed ``var()`` function.
        * ``'expansion-limit'``: variable substitution would expand to more
          than ``max_expanded_tokens`` tokens.
        * ``'url-not-allowed'``: URL token or ``url()`` function.
        * ``'function-not-allowed'``: function not in ``allowed_functions``.
        * ``'block-not-allowed'``: ``{}`` block in the value.

    .. attribute:: message

        Human-readable explanation of the drop, as a string.

    .. attribute:: line

        The line number of the dropped declaration in the source, starting
        at 1.

    .. attribute:: column

        The column number of the dropped declaration in the source, starting
        at 1.

    """
    __slots__ = ['column', 'line', 'message', 'name', 'reason']

    def __init__(self, name, reason, message, line, column):
        self.name = name
        self.reason = reason
        self.message = message
        self.line = line
        self.column = column

    def __repr__(self):
        return (
            f'<DroppedDeclaration {self.name!r} {self.reason} '
            f'at {self.line}:{self.column}>')


class SanitizedDeclarations:
    """Result of :func:`sanitize_declarations`.

    .. attribute:: declarations

        Kept declarations, as a list of :class:`~tinycss2.ast.Declaration`
        objects whose values have variables substituted and are guaranteed
        to contain no URL, no disallowed function, no parse error and no
        custom property reference.

    .. attribute:: dropped

        Dropped declarations and other rejected items, as a list of
        :class:`DroppedDeclaration` objects, in source order.

    .. automethod:: serialize

    """
    __slots__ = ['declarations', 'dropped']

    def __init__(self, declarations, dropped):
        self.declarations = declarations
        self.dropped = dropped

    def serialize(self):
        """Serialize kept declarations to a CSS declaration list string."""
        return ';'.join(
            declaration.serialize() for declaration in self.declarations)


class _BudgetExceededError(Exception):
    """Variable expansion would exceed the token budget."""


class _InvalidVarError(Exception):
    """A var() reference cannot be substituted and has no usable fallback."""

    def __init__(self, reason):
        self.reason = reason


def _parse_var_arguments(arguments):
    """Parse var() arguments.

    Return a ``(name, fallback)`` tuple where ``name`` is the custom
    property name (``None`` when the syntax is invalid) and ``fallback`` is
    the full token list after the first top-level comma, or ``None`` when
    there is no comma.

    """
    index = 0
    while index < len(arguments) and arguments[index].type == 'whitespace':
        index += 1
    if index == len(arguments):
        return None, None
    name_token = arguments[index]
    index += 1
    if name_token.type != 'ident' or not name_token.value.startswith('--'):
        return None, None
    while index < len(arguments) and arguments[index].type == 'whitespace':
        index += 1
    if index == len(arguments):
        return name_token.value, None
    if arguments[index] == ',':
        return name_token.value, arguments[index + 1:]
    return None, None


class _VarExpander:
    """Substitute var() references, with cycle detection and a token budget.

    The budget is charged with the actual number of substituted tokens
    (counted recursively) each time a variable is inserted, never with the
    number of variables.

    """

    def __init__(self, variables, max_expanded_tokens):
        self.variables = variables
        self.remaining = max_expanded_tokens
        # name -> (expanded tokens, recursive token count). Only successful,
        # cycle-free expansions are memoized: failures can depend on the
        # expansion stack or on the remaining budget.
        self.memo = {}

    def expand_declaration_value(self, tokens):
        """Return a new token list with var() references substituted."""
        expanded, count = self._expand(tokens, frozenset(), self.remaining,
                                       count_all=False)
        self.remaining -= count
        return expanded

    def _expand(self, tokens, stack, limit, count_all):
        """Expand tokens, returning (new tokens, substituted token count).

        ``limit`` bounds the substituted token count of the returned list;
        :class:`_BudgetExceededError` is raised as soon as it is exceeded, before
        a larger intermediate list is built. When ``count_all`` is true,
        every returned token counts, not only substituted ones: this is used
        for variable values and fallbacks, whose whole content is inserted
        by substitution.

        """
        result = []
        size = 0
        for token in tokens:
            if token.type == 'function' and token.lower_name == 'var':
                replacement, replacement_size = self._expand_var(
                    token, stack, limit - size)
                result.extend(replacement)
                size += replacement_size
            elif token.type == 'function':
                arguments, arguments_size = self._expand(
                    token.arguments, stack, limit - size, count_all)
                result.append(FunctionBlock(
                    token.source_line, token.source_column, token.name,
                    arguments))
                size += arguments_size + count_all
            elif token.type in ('() block', '[] block', '{} block'):
                content, content_size = self._expand(
                    token.content, stack, limit - size, count_all)
                result.append(type(token)(
                    token.source_line, token.source_column, content))
                size += content_size + count_all
            else:
                result.append(token)
                size += count_all
            if size > limit:
                raise _BudgetExceededError
        return result, size

    def _expand_var(self, var_function, stack, limit):
        name, fallback = _parse_var_arguments(var_function.arguments)
        if name is None:
            raise _InvalidVarError('invalid-var-syntax')
        if name in stack:
            reason = 'variable-cycle'
        elif name not in self.variables:
            reason = 'undefined-variable'
        else:
            try:
                return self._expand_variable(name, stack, limit)
            except _InvalidVarError as error:
                reason = error.reason
        if fallback is None:
            raise _InvalidVarError(reason)
        return self._expand(fallback, stack, limit, count_all=True)

    def _expand_variable(self, name, stack, limit):
        if name in self.memo:
            tokens, size = self.memo[name]
        else:
            tokens, size = self._expand(
                self.variables[name].value, stack | {name}, limit,
                count_all=True)
            self.memo[name] = (tokens, size)
        if size > limit:
            raise _BudgetExceededError
        return tokens, size


def _find_problem(tokens, allowed_functions):
    """Return a ``(reason, token)`` tuple for the first problem found in the
    final token tree, or ``None``."""
    for token in tokens:
        if token.type == 'url':
            return 'url-not-allowed', token
        elif token.type == 'error':
            return 'parse-error', token
        elif token.type == 'function':
            if token.lower_name == 'url':
                return 'url-not-allowed', token
            if token.lower_name not in allowed_functions:
                return 'function-not-allowed', token
            problem = _find_problem(token.arguments, allowed_functions)
            if problem is not None:
                return problem
        elif token.type == '{} block':
            return 'block-not-allowed', token
        elif token.type in ('() block', '[] block'):
            problem = _find_problem(token.content, allowed_functions)
            if problem is not None:
                return problem
    return None


def sanitize_declarations(input, allowed_properties, allowed_functions=(),
                          max_expanded_tokens=1000):
    """Sanitize a CSS declaration list (eg. a ``style`` attribute content).

    :type input: :obj:`str` or :term:`iterable`
    :param input: A string or an iterable of :term:`component values`.
    :param allowed_properties:
        A set (or other container) of property names that are kept.
        Comparison is ASCII case-insensitive. Custom properties are never
        kept, regardless of this set.
    :param allowed_functions:
        A set (or other container) of pure computation function names (eg.
        ``calc``, ``min``, ``max``) allowed in values, compared ASCII
        case-insensitively. Their arguments are checked recursively.
        ``url()`` is always rejected, even if listed here.
    :param max_expanded_tokens:
        Maximum total number of tokens inserted by variable substitution
        over the whole input. Declarations exceeding the budget are dropped.
    :returns: A :class:`SanitizedDeclarations` object.

    """
    allowed_properties = {_ascii_lower(name) for name in allowed_properties}
    allowed_functions = {_ascii_lower(name) for name in allowed_functions}
    nodes = parse_blocks_contents(
        input, skip_comments=True, skip_whitespace=True)

    # Resolve custom property duplicates with the cascade: !important wins,
    # then the last declaration of the same priority. Names are
    # case-sensitive and already unescaped by the tokenizer.
    variables = {}
    for node in nodes:
        if node.type == 'declaration' and node.name.startswith('--'):
            previous = variables.get(node.name)
            if previous is None or node.important >= previous.important:
                variables[node.name] = node

    expander = _VarExpander(variables, max_expanded_tokens)
    declarations = []
    dropped = []
    for node in nodes:
        if node.type != 'declaration':
            reason = (
                'parse-error' if node.type == 'error' else 'not-a-declaration')
            dropped.append(DroppedDeclaration(
                None, reason, f'{node.type} is not a declaration',
                node.source_line, node.source_column))
            continue
        if node.name.startswith('--'):
            dropped.append(DroppedDeclaration(
                node.name, 'custom-property',
                'Custom property definitions are not kept',
                node.source_line, node.source_column))
            continue
        if node.lower_name not in allowed_properties:
            dropped.append(DroppedDeclaration(
                node.name, 'property-not-allowed',
                f'Property {node.name!r} is not allowed',
                node.source_line, node.source_column))
            continue
        try:
            value = expander.expand_declaration_value(node.value)
        except _BudgetExceededError:
            dropped.append(DroppedDeclaration(
                node.name, 'expansion-limit',
                f'Variable expansion of {node.name!r} exceeds '
                f'{max_expanded_tokens} tokens',
                node.source_line, node.source_column))
            continue
        except _InvalidVarError as error:
            dropped.append(DroppedDeclaration(
                node.name, error.reason,
                f'Invalid var() reference in {node.name!r}: {error.reason}',
                node.source_line, node.source_column))
            continue
        problem = _find_problem(value, allowed_functions)
        if problem is not None:
            reason, token = problem
            dropped.append(DroppedDeclaration(
                node.name, reason,
                f'{reason} in {node.name!r} at '
                f'{token.source_line}:{token.source_column}',
                node.source_line, node.source_column))
            continue
        declarations.append(Declaration(
            node.source_line, node.source_column, node.name, node.lower_name,
            value, node.important))
    return SanitizedDeclarations(declarations, dropped)
