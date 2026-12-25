"""Ilustraciones y preprensa gráfica, sin interfaz: qué es cada imagen, láminas dobles, limpieza para tinta, peso del
libro y portadas. No importa convert (convert.images se apoya en este paquete)."""
from .analyze import (
    ImageProfile,
    SpreadPair,
    detect_split_spreads,
    inspect_image,
    phash_distance,
)
from .budget import (
    KINDLE_MAIL_MB,
    MB,
    BudgetReport,
    ImageStats,
    fit_size_budget,
    limit_book,
    preview_budget,
    text_overhead,
    zip_overhead,
)
from .covers import (
    COVER_STYLES,
    WITH_PICTURE,
    compose,
    cover_picture,
    crop_cover_2_3,
    text_cover,
)
from .prepress import (
    EINK_CURVE,
    apply_recipe,
    apply_recipes,
    auto_color_to_gray,
    auto_trim,
    clean_bw_illustration,
    optimize_for_eink,
    shrink,
)
from .raster import MAX_IMAGE_PIXELS, ArtworkError, in_format, lighter_jpeg, portable
from .spreads import rotate_spread, split_spread, stitch_orders, stitch_spread
