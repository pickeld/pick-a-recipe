"""Shared upload step for recipe artifacts.

Used by both extraction pipelines and the approval-resume flow so target
handling (the built-in library, Tandoor, Mealie) lives in exactly one place.
"""

from __future__ import annotations

from typing import Optional

from helpers import setup_logger

logger = setup_logger('upload')

TARGET_LABELS = {'library': 'Library', 'tandoor': 'Tandoor', 'mealie': 'Mealie'}


class TargetNotConfigured(ValueError):
    """An external target was chosen but its URL or API token is not set.

    Raised before any HTTP request, so the caller gets a clear message instead
    of whatever `requests` says about an empty base URL.
    """

    code = 'target_not_configured'

    def __init__(self, target: str):
        self.target = target
        label = TARGET_LABELS.get(target, target)
        super().__init__(
            f'{label} is not set up: add its URL and API token in Settings')


def is_target_configured(target: str) -> bool:
    """True when `target` can be sent to: the library always, others need URL + token."""
    from config import config

    if target == 'library':
        return True
    if target == 'mealie':
        return bool(config.MEALIE_HOST.strip() and config.MEALIE_API_KEY.strip())
    if target == 'tandoor':
        return bool(config.TANDOOR_HOST.strip() and config.TANDOOR_API_KEY.strip())
    return False


def get_configured_targets() -> list[str]:
    """Targets a recipe can be sent to right now, enabled or not, in label order."""
    return [t for t in TARGET_LABELS if is_target_configured(t)]


def get_enabled_targets() -> list[str]:
    """Return the upload targets currently enabled in Settings, in order."""
    from config import config

    targets = []
    if config.LIBRARY_ENABLED:
        targets.append('library')
    if config.TANDOOR_ENABLED:
        targets.append('tandoor')
    if config.MEALIE_ENABLED:
        targets.append('mealie')
    return targets


def format_targets(targets: list[str]) -> str:
    """Human-readable label, e.g. 'Library & Mealie' or 'Mealie'."""
    labels = [TARGET_LABELS.get(t, t) for t in targets]
    if len(labels) > 1:
        return ' & '.join(labels)
    return labels[0] if labels else 'no target'


def upload_to_target(target: str, recipe_data: dict, image_path: Optional[str], *,
                     units: str = 'original') -> bool:
    """Send one recipe to one target. Raises on failure; True if the image went too.

    The Library keeps the recipe as written. Mealie and Tandoor get their own
    copy in ``units`` (kitchen/export_units.py).
    """
    if target in TARGET_LABELS and not is_target_configured(target):
        raise TargetNotConfigured(target)
    if target == 'library':
        from kitchen.library import save_pipeline_recipe
        save_pipeline_recipe(recipe_data, image_path)
        return bool(image_path)
    if target not in ('tandoor', 'mealie'):
        raise ValueError(f'Unknown target: {target}')
    from kitchen.export_units import schema_export_copy
    outbound = schema_export_copy(recipe_data, units)
    if target == 'tandoor':
        from tandoor import Tandoor
        tandoor = Tandoor()
        result = tandoor.create_recipe(outbound)
        if image_path and result.get('id'):
            return bool(tandoor.upload_image(result['id'], image_path))
        return False
    from mealie import Mealie
    mealie = Mealie()
    result = mealie.create_recipe(outbound)
    recipe_slug = result.get('slug') or result.get('id')
    if image_path and recipe_slug:
        return bool(mealie.upload_image(recipe_slug, image_path))
    return False


def upload_recipe_to_targets(recipe_data: dict, image_path: Optional[str], *,
                             username: str | None = None) -> tuple[str, list]:
    """Upload recipe (+ optional image) to all enabled targets.

    External targets get the recipe in ``username``'s units setting, read
    once here; without an account (CLI, legacy jobs) it goes as written.

    Returns (final_target_label, failures) where failures is a list of
    (target, error_message) tuples. Raises nothing for individual target
    errors; callers decide how to report them. When nothing is enabled a
    synthetic failure is returned so callers surface a clear message.
    """
    name = recipe_data.get('name') or recipe_data.get('title') or 'Untitled'
    targets = get_enabled_targets()
    if not targets:
        logger.info(
            f'[Upload] "{name}" was not saved. No destination is enabled. '
            'Turn on the Library, Mealie or Tandoor in Settings.'
        )
        return 'none', [('none',
                         'No destination is enabled — turn on the Library, '
                         'Mealie and/or Tandoor in Settings')]

    logger.info(f'[Upload] Sending "{name}" to {format_targets(targets)}.')
    units, units_error = 'original', None
    if any(t != 'library' for t in targets):
        from kitchen.export_units import account_units
        try:
            units = account_units(username)
        except Exception as lookup_error:
            logger.error(f'[Upload] Could not read the units setting of {username!r}: {lookup_error}')
            units_error = 'Could not read the account units setting'
    results: list[tuple[str, bool, Optional[str]]] = []
    for target in targets:
        try:
            if units_error and target != 'library':
                raise RuntimeError(units_error)
            upload_to_target(target, recipe_data, image_path, units=units)
            results.append((target, True, None))
        except Exception as upload_error:
            label = TARGET_LABELS.get(target, target)
            logger.error(f'[Upload] {label} did not accept "{name}": {upload_error}')
            results.append((target, False, str(upload_error)))

    final_target = format_targets(targets)
    failed = [r for r in results if not r[1]]
    if failed and len(failed) < len(targets):
        succeeded = [r[0] for r in results if r[1]]
        final_target = format_targets(succeeded)

    if not failed:
        logger.info(f'[Upload] "{name}" is now in {final_target}.')
    return final_target, [(t, msg) for t, ok, msg in failed]
