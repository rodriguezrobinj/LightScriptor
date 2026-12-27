"""Series de varios tomos, sin interfaz: el índice de tomos (catalog), el canon de nombres y términos (canon), lo que no
cuadra entre ellos (coherence) y los cambios en varias revisiones a la vez (sync)."""
from .canon import build_canon, characters, names_in, refresh_names, same_term, unread
from .catalog import (
    digest,
    discover_series,
    gather,
    load_series,
    missing_volumes,
    pin_design,
    read_volume,
    register_volume,
    save_series,
    series_id,
)
from .cards import (
    LOCKED,
    PROPOSED,
    aliases,
    clean_cards,
    export_canon,
    import_canon,
    merge_cards,
    with_state,
)
from .coherence import audit_series, design_differences, master_design, summary
from .files import (
    DONE,
    STALE,
    path_key,
    read_review,
    review_path,
    sources,
    volume_epub,
    volume_status,
)
from .model import (
    DESIGN,
    ISSUES,
    KINDS,
    VOCAB,
    Canon,
    CanonEntry,
    SeriesIssue,
    SeriesRecord,
    VolumeRef,
    volume_number,
)
from .sync import (
    SyncResult,
    apply_canon_replacement,
    build_series_report,
    merge_styles,
    replace_term,
    sync_design,
)
