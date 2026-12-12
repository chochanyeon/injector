"""Decode configuration and evidence without silently accepting duplicate properties."""
import json


class StrictJSONError(ValueError):
    pass


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise StrictJSONError("duplicate JSON property")
        result[key] = value
    return result


def _constant(_value):
    raise StrictJSONError("non-JSON numeric constant")


def decode_json(text):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=_constant)
    except json.JSONDecodeError as error:
        raise StrictJSONError(f"invalid JSON at line {error.lineno}, column {error.colno}") from error
    except RecursionError as error:
        raise StrictJSONError("JSON is nested too deeply") from error
    except StrictJSONError:
        raise
    except ValueError as error:
        raise StrictJSONError("invalid JSON number") from error
