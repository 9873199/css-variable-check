"""Tests for tinycss2.sanitizer.

All samples are plain text; the example.invalid URLs below are never
fetched, they only exist as tokens.

"""

import tinycss2
from tinycss2.sanitizer import sanitize_declarations

PROPERTIES = {'color', 'background', 'content', 'width', 'font-family',
              'border'}
FUNCTIONS = {'calc', 'min', 'max'}


def sanitize(source, properties=PROPERTIES, functions=FUNCTIONS,
             max_expanded_tokens=1000):
    return sanitize_declarations(
        source, allowed_properties=properties, allowed_functions=functions,
        max_expanded_tokens=max_expanded_tokens)


def reasons(result):
    return [drop.reason for drop in result.dropped]


def test_escaped_url_token_through_variable():
    result = sanitize(
        '--paint:u\\72l(https://example.invalid/x); color:var(--paint)')
    assert result.declarations == []
    assert reasons(result) == ['custom-property', 'url-not-allowed']
    assert result.dropped[1].name == 'color'
    assert (result.dropped[1].line, result.dropped[1].column) == (1, 43)


def test_url_letters_inside_string_are_kept():
    result = sanitize('content:"url(fake)"')
    assert [d.serialize() for d in result.declarations] == [
        'content:"url(fake)"']
    assert result.dropped == []


def test_direct_url_token_and_url_function():
    for source in (
            'background:url(https://example.invalid/x)',
            'background:URL("https://example.invalid/x")',
            'background:u\\72l("https://example.invalid/x")'):
        result = sanitize(source)
        assert result.declarations == []
        assert reasons(result) == ['url-not-allowed']


def test_url_rejected_even_when_listed_as_allowed_function():
    result = sanitize(
        'background:url("https://example.invalid/x")',
        functions={'calc', 'url'})
    assert result.declarations == []
    assert reasons(result) == ['url-not-allowed']


def test_fallback_may_nest_var_and_contains_commas():
    result = sanitize(
        '--a:var(--b);--b:var(--a);'
        'color:var(--undefined, var(--also-undefined, red))')
    assert [d.serialize() for d in result.declarations] == ['color:  red']
    result = sanitize('font-family:var(--undefined, Arial, sans-serif)')
    assert [d.serialize() for d in result.declarations] == [
        'font-family: Arial, sans-serif']


def test_fallback_is_not_split_on_nested_commas():
    result = sanitize(
        'width:var(--undefined, calc(min(1px, 2px) + 3px))')
    assert [d.serialize() for d in result.declarations] == [
        'width: calc(min(1px, 2px) + 3px)']


def test_duplicate_custom_properties_last_wins():
    result = sanitize('--a:url(https://example.invalid/x);--a:red;'
                      'color:var(--a)')
    assert [d.serialize() for d in result.declarations] == ['color:red']


def test_duplicate_custom_properties_important_wins():
    result = sanitize('--a:red;--a:url(https://example.invalid/x)!important;'
                      'color:var(--a)')
    assert result.declarations == []
    assert reasons(result) == [
        'custom-property', 'custom-property', 'url-not-allowed']
    # An important definition keeps winning over a later normal one.
    result = sanitize('--a:url(https://example.invalid/x)!important;--a:red;'
                      'color:var(--a)')
    assert result.declarations == []
    assert reasons(result) == [
        'custom-property', 'custom-property', 'url-not-allowed']


def test_variable_names_are_case_sensitive():
    result = sanitize('--A:red;color:var(--a)')
    assert result.declarations == []
    assert reasons(result) == ['custom-property', 'undefined-variable']
    result = sanitize('--A:red;color:var(--A)')
    assert [d.serialize() for d in result.declarations] == ['color:red']


def test_function_names_follow_css_syntax():
    result = sanitize('width:CALC(1px + 2px)')
    assert [d.serialize() for d in result.declarations] == [
        'width:CALC(1px + 2px)']
    result = sanitize('width:c\\61lc(1px + 2px)')
    assert [d.serialize() for d in result.declarations] == [
        'width:calc(1px + 2px)']
    result = sanitize('width:var(--undefined, MIN(1px, 2px))')
    assert [d.serialize() for d in result.declarations] == [
        'width: MIN(1px, 2px)']


def test_variable_cycle_invalidates_consumers_but_fallback_survives():
    result = sanitize(
        '--a:var(--b);--b:var(--a);'
        'color:var(--a);background:var(--a, blue);border:1px solid')
    assert [d.serialize() for d in result.declarations] == [
        'background: blue', 'border:1px solid']
    assert reasons(result) == [
        'custom-property', 'custom-property', 'variable-cycle']


def test_self_referencing_variable():
    result = sanitize('--a:var(--a);color:var(--a)')
    assert result.declarations == []
    assert reasons(result) == ['custom-property', 'variable-cycle']


def test_undefined_variable_with_fallback_is_kept():
    result = sanitize('color:var(--undefined, #fff)')
    assert [d.serialize() for d in result.declarations] == ['color: #fff']


def test_malformed_var_is_dropped():
    for source in ('color:var()', 'color:var(red)', 'color:var(--a b)'):
        result = sanitize(source)
        assert result.declarations == []
        assert reasons(result) == ['invalid-var-syntax']


def test_var_fallback_is_the_full_token_stream_after_first_comma():
    # Per CSS Variables, everything after the first comma is the fallback,
    # even when it starts with another comma.
    result = sanitize('color:var(--undefined,, red)')
    assert [d.serialize() for d in result.declarations] == ['color:, red']


def test_allowed_functions_are_checked_recursively():
    result = sanitize('width:calc(1px + 2px)')
    assert len(result.declarations) == 1
    result = sanitize(
        '--x:url(https://example.invalid/x);width:calc(var(--x))')
    assert result.declarations == []
    assert reasons(result) == ['custom-property', 'url-not-allowed']
    result = sanitize('width:min(1px, url(https://example.invalid/x))')
    assert result.declarations == []
    assert reasons(result) == ['url-not-allowed']
    result = sanitize('width:max(1px, image-set("x" 1x))')
    assert result.declarations == []
    assert reasons(result) == ['function-not-allowed']


def test_disallowed_property_is_dropped():
    result = sanitize('position:fixed;color:red')
    assert [d.serialize() for d in result.declarations] == ['color:red']
    assert reasons(result) == ['property-not-allowed']
    assert result.dropped[0].name == 'position'


def test_property_names_are_ascii_case_insensitive_and_unescaped():
    result = sanitize('COLOR:red;\\63olor:blue')
    assert [d.serialize() for d in result.declarations] == [
        'COLOR:red', 'color:blue']


def test_comments_do_not_change_results():
    result = sanitize('color/**/:/**/red/**/!important')
    assert [d.serialize() for d in result.declarations] == [
        'color:red!important']
    # A comment does not merge surrounding tokens into a url() function.
    result = sanitize('color:u/**/rl(https://example.invalid/x)')
    assert result.declarations == []
    assert reasons(result) == ['function-not-allowed']


def test_parse_errors_are_dropped():
    result = sanitize('content:"unterminated')
    assert result.declarations == []
    assert reasons(result) == ['parse-error']
    result = sanitize('background:url(bad url)')
    assert result.declarations == []
    assert reasons(result) == ['parse-error']
    result = sanitize('color')
    assert result.declarations == []
    assert reasons(result) == ['parse-error']


def test_blocks_are_checked():
    result = sanitize('color:[url(https://example.invalid/x)]')
    assert result.declarations == []
    assert reasons(result) == ['url-not-allowed']
    result = sanitize('color:(var(--undefined, red))')
    assert [d.serialize() for d in result.declarations] == ['color:( red)']
    result = sanitize('color:{}')
    assert result.declarations == []
    assert reasons(result) == ['block-not-allowed']


def test_at_rules_and_qualified_rules_are_dropped():
    result = sanitize('@import "https://example.invalid/x";color:red')
    assert [d.serialize() for d in result.declarations] == ['color:red']
    assert reasons(result) == ['not-a-declaration']
    result = sanitize('color:red;x{color:blue}')
    assert [d.serialize() for d in result.declarations] == ['color:red']
    assert reasons(result) == ['not-a-declaration']


def test_expansion_limit_counts_substituted_tokens():
    # Each level doubles the substituted token count.
    source = '--a0:1px;'
    for i in range(1, 8):
        source += f'--a{i}:var(--a{i - 1}) var(--a{i - 1});'
    source += 'width:var(--a7);border:0'
    result = sanitize(source, max_expanded_tokens=1000)
    assert [d.name for d in result.declarations] == ['width', 'border']
    result = sanitize(source, max_expanded_tokens=100)
    assert [d.name for d in result.declarations] == ['border']
    assert result.dropped[-1].reason == 'expansion-limit'
    assert result.dropped[-1].name == 'width'


def test_expansion_limit_is_shared_across_declarations():
    source = '--a:1px 2px 3px 4px;width:var(--a);color:var(--a, red)'
    # The variable value expands to 8 tokens (whitespace included). The
    # first declaration consumes them, 2 remain: not enough for the second
    # substitution, and its fallback is not even reached.
    result = sanitize(source, max_expanded_tokens=10)
    assert [d.name for d in result.declarations] == ['width']
    assert result.dropped[-1].reason == 'expansion-limit'


def test_expansion_limit_does_not_count_plain_tokens():
    result = sanitize(
        'width:calc(1px + 2px) 3px 4px 5px', max_expanded_tokens=0)
    assert len(result.declarations) == 1


def test_important_flag_is_preserved():
    result = sanitize('color:red!important')
    assert [d.serialize() for d in result.declarations] == [
        'color:red!important']


def test_positions_of_dropped_declarations():
    result = sanitize('color:red;\nposition:fixed;\nwidth:var(--missing)')
    assert [(d.line, d.column) for d in result.dropped] == [(2, 1), (3, 1)]


def test_serialize_round_trip_does_not_loosen():
    sources = [
        '--paint:u\\72l(https://example.invalid/x);color:var(--paint)',
        'content:"url(fake)";width:calc(min(1px, 2px) + var(--u, 3px))',
        '--a:var(--b);--b:var(--a);color:var(--a, blue)',
        'font-family:var(--undefined, Arial, sans-serif)',
        'color:red!important;position:fixed',
    ]
    for source in sources:
        first = sanitize(source)
        serialized = first.serialize()
        second = sanitize(serialized)
        # Re-parsing and re-sanitizing keeps exactly the same declarations
        # and drops nothing.
        assert second.dropped == []
        assert second.serialize() == serialized
        assert '--' not in serialized


def test_custom_properties_do_not_leak_between_calls():
    sanitize('--paint:url(https://example.invalid/x)')
    result = sanitize('color:var(--paint)')
    assert result.declarations == []
    assert reasons(result) == ['undefined-variable']


def test_parsing_api_is_unchanged():
    declarations = tinycss2.parse_declaration_list(
        'color:red;--a:1;width:var(--a)')
    assert [d.type for d in declarations] == ['declaration'] * 3
    assert declarations[1].name == '--a'
