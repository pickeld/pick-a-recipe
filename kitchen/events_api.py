"""Event menu endpoints: /api/kitchen/events."""

from __future__ import annotations

from flask import jsonify, request

from kitchen import events, shopping
from kitchen.shopping_api import _list_id, _payload
from kitchen.web import body, current_user, notify, protected_blueprint

bp = protected_blueprint("kitchen_events", __name__)


@bp.get("/events/presets")
def list_presets():
    return jsonify({"presets": events.presets(), "courses": list(events.COURSES),
                    "limits": {"guests": [events.MIN_GUESTS, events.MAX_GUESTS], "dishes": events.MAX_DISHES}})


@bp.get("/events")
def list_events():
    return jsonify({"events": events.list_events()})


@bp.post("/events")
def create_event():
    event_id = events.create_event(body(), created_by=current_user())
    notify("events")
    return jsonify(events.get_event(event_id)), 201


@bp.get("/events/<int:event_id>")
def get_event(event_id: int):
    return jsonify(events.get_event(event_id, guests=request.args.get("guests")))


@bp.patch("/events/<int:event_id>")
def update_event(event_id: int):
    events.update_event(event_id, body())
    notify("events", event_id=event_id)
    return jsonify(events.get_event(event_id))


@bp.delete("/events/<int:event_id>")
def delete_event(event_id: int):
    events.delete_event(event_id)
    notify("events", event_id=event_id)
    return jsonify({"status": "deleted"})


@bp.post("/events/<int:event_id>/dishes")
def add_dish(event_id: int):
    data = body()
    dish_id = events.add_dish(event_id, data.get("recipe_id"), data.get("course"))
    notify("events", event_id=event_id)
    return jsonify({"id": dish_id}), 201


@bp.patch("/events/<int:event_id>/dishes/<int:dish_id>")
def update_dish(event_id: int, dish_id: int):
    events.update_dish(event_id, dish_id, body())
    notify("events", event_id=event_id)
    return jsonify({"status": "ok"})


@bp.delete("/events/<int:event_id>/dishes/<int:dish_id>")
def remove_dish(event_id: int, dish_id: int):
    events.remove_dish(event_id, dish_id)
    notify("events", event_id=event_id)
    return jsonify({"status": "deleted"})


@bp.post("/events/<int:event_id>/shopping")
def to_shopping(event_id: int):
    list_id = _list_id(body().get("list_id"))
    result = shopping.generate_from_event(list_id, event_id)
    notify("shopping", list_id=list_id)
    return jsonify({**result, **_payload(list_id)})
