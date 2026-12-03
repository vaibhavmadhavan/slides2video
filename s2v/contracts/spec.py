"""JSON Schema for scene specs (scene_catalogue.md §4-§5). Semantic checks live in s2v.specs.validate."""
from __future__ import annotations

from ..config import ANCHORS, CAMERA_MOVES, OBJECT_KINDS, PALETTE_ROLES, PIPELINE_TYPES, SCENE_TYPES, SIZE_ROLES, VERBS

ID = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,40}$"}
COLOR = {"type": "string", "enum": PALETTE_ROLES}       # hex is rejected because it is not in the enum
SIZE = {"type": "string", "enum": SIZE_ROLES}
DIR = {"type": "string", "enum": ["UP", "DOWN", "LEFT", "RIGHT"]}
NUM = {"type": "number"}
BOX = {"type": "array", "items": NUM, "minItems": 4, "maxItems": 4}

POSITION = {
    "oneOf": [
        {"type": "string", "enum": list(ANCHORS)},
        {"type": "object", "required": ["next_to"], "additionalProperties": False,
         "properties": {"next_to": ID, "dir": DIR, "buff": NUM}},
        {"type": "object", "required": ["at"], "additionalProperties": False,
         "properties": {"at": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 2}}},
    ]
}

COMMON = {
    "id": ID,
    "kind": {"type": "string", "enum": OBJECT_KINDS},
    "position": POSITION,
    "color": COLOR,
    "size": SIZE,
}

KIND_PROPS: dict[str, dict] = {
    "text": {"text": {"type": "string", "minLength": 1}, "mono": {"type": "boolean"}},
    "bullets": {
        "title": {"type": ["string", "null"]},
        "items": {"type": "array", "minItems": 1, "items": {
            "type": "object", "required": ["id", "text"], "additionalProperties": False,
            "properties": {"id": ID, "text": {"type": "string", "minLength": 1},
                           "level": {"type": "integer", "enum": [0, 1]}}}},
    },
    "tex": {
        "latex": {"type": "string", "minLength": 1},
        "parts": {"type": "array", "items": {
            "type": "object", "required": ["id", "tex"], "additionalProperties": False,
            "properties": {"id": ID, "tex": {"type": "string", "minLength": 1}}}},
        "sympy": {"type": ["string", "null"]},
        "source_eq": {"type": ["string", "null"]},
    },
    "image": {
        "source": {"type": "string", "pattern": r"^(slide:\d+|image:i\d+\.\d+)$"},
        "full": {"type": "boolean"},
        "regions": {"type": "array", "items": {
            "type": "object", "required": ["id", "box"], "additionalProperties": False,
            "properties": {"id": ID, "box": {"oneOf": [BOX, {"type": "string", "pattern": r"^[xeti]\d+\.\d+$"}]},
                           "text": {"type": "string"}}}},
    },
    "table": {
        "header": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": ["string", "number"]}}},
        "columns": {"type": "array", "items": {"type": "string"}},
        "tex_cells": {"type": "boolean"},
    },
    "axes": {
        "x_range": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 3},
        "y_range": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 3},
        "x_label": {"type": ["string", "null"]}, "y_label": {"type": ["string", "null"]},
    },
    "graph": {"axes": ID, "fn": {"type": "string", "minLength": 1},
              "domain": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 2}},
    "points": {"axes": ID, "data": {"type": "array", "items": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 2}}},
    "tracker": {"axes": ID, "on": ID, "var": {"type": "string"}, "from": NUM, "to": NUM},
    "node": {"label": {"type": "string"}, "shape": {"type": "string", "enum": ["box", "circle", "round"]},
             "pos": {"type": "array", "items": NUM, "minItems": 2, "maxItems": 2}},
    "edge": {"from": ID, "to": ID, "directed": {"type": "boolean"}, "label": {"type": ["string", "null"]}},
    "code": {"lines": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
    "shape": {"shape": {"type": "string", "enum": ["rectangle", "circle", "arrow", "line", "dot"]},
              "width": NUM, "height": NUM, "to": {"type": "array", "items": NUM}},
    "group": {"members": {"type": "array", "items": ID}},
}
REQUIRED_BY_KIND = {
    "text": ["text"], "bullets": ["items"], "tex": ["latex"], "image": ["source"],
    "axes": ["x_range", "y_range"], "graph": ["axes", "fn"], "points": ["axes", "data"],
    "tracker": ["axes", "on", "from", "to"], "node": ["label"], "edge": ["from", "to"],
    "code": ["lines"], "group": ["members"], "table": [], "shape": ["shape"],
}


def _object_schema() -> dict:
    branches = []
    for kind, props in KIND_PROPS.items():
        branches.append({
            "if": {"properties": {"kind": {"const": kind}}, "required": ["kind"]},
            "then": {"required": REQUIRED_BY_KIND.get(kind, []),
                     "properties": props,
                     "propertyNames": {"enum": list(COMMON) + list(props)}},
        })
    return {"type": "object", "required": ["id", "kind"], "properties": COMMON, "allOf": branches}


def _action_schema() -> dict:
    verb_props = {}
    for v in VERBS:
        verb_props[v] = {}  # args validated semantically (forms differ per verb)
    return {
        "type": "object",
        "minProperties": 1,
        "properties": {**verb_props, "with_prev": {"type": "boolean"},
                       "at": {"type": "number", "minimum": 0, "maximum": 1},
                       "run_time": {"type": "number", "minimum": 0}},
        "additionalProperties": False,
    }


def spec_schema() -> dict:
    camera = {
        "type": "object", "required": ["beat", "move"], "additionalProperties": False,
        "properties": {"beat": {"type": "integer", "minimum": 0},
                       "move": {"type": "string", "enum": list(CAMERA_MOVES)},
                       "target": {"type": ["string", "null"]},
                       "run_time": {"type": "number", "minimum": 0}},
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "s2v/spec.schema.json",
        "title": "s2v scene spec",
        "type": "object",
        "required": ["schema_version", "scene", "type", "slides", "objects", "beats"],
        "additionalProperties": False,
        "properties": {
            "schema_version": {"const": 1},
            "scene": {"type": "string", "pattern": r"^[a-z][a-z0-9_]{2,40}$"},
            "type": {"type": "string", "enum": SCENE_TYPES + PIPELINE_TYPES},
            "slides": {"type": "array", "items": {"type": "integer"}},
            "layout": {"type": ["string", "null"]},
            "illustrative": {"type": "boolean"},
            "class": {"type": "string", "pattern": r"^[A-Z][A-Za-z0-9]{1,60}$"},
            "brief": {"type": "string"},
            "continuity": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "uses": {"type": "array", "items": {
                        "type": "object", "required": ["scene", "object"], "additionalProperties": False,
                        "properties": {"scene": {"type": "string"}, "object": ID, "as": ID}}},
                    "keep": {"type": "array", "items": ID},
                },
            },
            "camera": {"type": "array", "items": camera},
            "objects": {"type": "array", "items": _object_schema()},
            "steps": {"type": "array", "items": {
                "type": "object", "required": ["n"], "additionalProperties": False,
                "properties": {"n": {"type": "integer", "minimum": 1}, "line": {"type": ["integer", "null"]},
                               "state": {"type": "object"}}}},
            "check": {"type": ["object", "null"], "additionalProperties": False,
                      "properties": {"init": {"type": "object"}, "update": {"type": ["string", "object"]},
                                     "tol": NUM}},
            "beats": {"type": "array", "items": {
                "type": "object", "required": ["id", "do"], "additionalProperties": False,
                "properties": {"id": {"type": "string"}, "text": {"type": "string"},
                               "do": {"type": "array", "items": _action_schema()}}}},
        },
    }
