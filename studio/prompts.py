"""Short stage-specific prompts. No automatic prompt expansion."""
import json

STRUCTURE = ("Keep the input camera angle, perspective, distance and framing: no zoom, crop, rotation or recentering. "
             "Keep the building's position, shape, size, floors and openings unchanged.")
DESIGN_STRUCTURE = "Keep the building structure, size, openings and camera angle unchanged; no zoom or crop."
NO_LOGOS = "No logos, brand marks or watermarks."
PHOTO_EDIT = "Edit this photo directly; no picture frame, border or added scenery."
DESIGN_NEGATIVE = ("zoomed in, close-up, cropped building, recentered building, rotated view, front-on conversion, "
                   "changed building shape, moved openings, extra floors, changed camera angle, changed perspective, "
                   "unfinished facade, incomplete cladding, floating panels, disconnected trim, impossible construction, logos, brand marks, watermarks, picture frame, poster, border, added scenery")
CLEANUP = ("Central building only. Remove surrounding buildings, people, trees, vegetation, vehicles, debris, garbage, tools, "
           "loose construction materials, scaffolding, temporary wooden/bamboo props, shuttering planks, ladders and loose wires. "
           "Remove protruding steel rods/rebar from roof, beam and slab edges. Remove logos, drawn markings and photo overlays. "
           "Preserve permanent columns, beams, slabs, walls, stairs, railings and openings. Restore clean ground and sky. "
           + DESIGN_STRUCTURE + " No facade redesign.")
NEGATIVE = "changed geometry, extra floors, moved windows, warped lines, people, debris, cartoon, CGI, text, watermark, logos, brand marks"
SIGNAGE_NEGATIVE = ", ".join(part for part in NEGATIVE.split(", ") if part != "text")
IMAGE_NEGATIVE = NEGATIVE + ", changed camera angle, changed perspective, front-on conversion, rotated building, cropped building, enlarged building"
SIGNAGE_IMAGE_NEGATIVE = ", ".join(part for part in IMAGE_NEGATIVE.split(", ") if part != "text")
VIDEO = ("Slow, subtle camera push-in showing this finished building. Keep its architecture and materials stable. "
         "Natural daylight, realistic motion, no morphing or new objects.")
CAMERA_MOVEMENTS = {
    "curve": "Gentle curved sweep across the front",
    "up-down": "Slow upward rise, then downward return",
    "curve-rise": "Gentle curved sweep with a slow rise",
}


def video_prompt(movement="curve"):
    motion = {
        "curve": "Move the camera slowly along a shallow left-to-right curved arc across the building front.",
        "up-down": "Slowly raise the camera from the lower facade toward the roof, then gently descend.",
        "curve-rise": "Move the camera along a shallow left-to-right curved arc while slowly rising.",
    }[movement]
    return (motion + " Keep the whole building in view. Preserve its architecture, dimensions and materials. "
            "Keep any plain sign text unchanged. No logos or watermarks. Smooth continuous shot, natural daylight, no cuts or morphing.")


BUILDING_SUBTYPES = {
    "residential": {
        "house": ("Independent house", "welcoming entrance finishes and balanced wall accents"),
        "villa": ("Villa", "refined feature surfaces and elegant entrance detailing"),
        "bungalow": ("Bungalow", "calm horizontal finish bands and warm entrance accents"),
        "duplex": ("Duplex home", "coordinated floor finishes and a distinct entry accent"),
        "row-house": ("Row house / townhouse", "slim vertical accents and a compact entrance identity"),
        "apartments": ("Apartment building", "consistent balcony finishes and a clear shared entrance"),
        "farmhouse": ("Farmhouse", "earthy wall finishes and relaxed natural textures"),
        "builder-floor": ("Builder-floor residence", "individual floor accents within a cohesive facade"),
    },
    "commercial": {
        "clothing-shop": ("Clothing shop / boutique", "stylish display framing and fashion boutique finishes"),
        "mall": ("Shopping mall", "unified retail frontage and a prominent entrance identity"),
        "bakery": ("Bakery", "warm craft textures and inviting display surrounds"),
        "cafe": ("Cafe / coffee shop", "cozy coffeehouse finishes and warm entrance detailing"),
        "restaurant": ("Restaurant", "rich dining frontage and a welcoming entrance accent"),
        "clinic": ("Medical clinic", "clean reassuring finishes and clear entrance identification"),
        "dental-clinic": ("Dental clinic", "bright precise finishes and a calm clinical identity"),
        "pharmacy": ("Pharmacy", "crisp practical frontage and clear dispensary identification"),
        "office": ("Office building", "orderly professional finishes and restrained entrance emphasis"),
        "showroom": ("Product showroom", "bold display surrounds and polished showcase finishes"),
        "grocery": ("Grocery / convenience shop", "friendly neighborhood frontage and practical display framing"),
        "supermarket": ("Supermarket", "coherent retail finish bands and visible entrance emphasis"),
        "salon": ("Salon / beauty studio", "elegant beauty studio finishes and soft accent detailing"),
        "jewellery-shop": ("Jewellery shop", "precise premium display framing and refined metallic accents"),
        "hotel": ("Hotel / guesthouse", "cohesive hospitality finishes and a distinguished arrival accent"),
        "gym": ("Gym / fitness studio", "energetic contrast bands and strong fitness studio identity"),
        "school": ("School / learning centre", "welcoming educational frontage and restrained cheerful color accents"),
        "general-shop": ("General retail shop", "adaptable shopfront finishes and a clear retail identity"),
    },
}
DEFAULT_SUBTYPES = {"residential": "house", "commercial": "general-shop"}

EXTRA_THEMES = {
    "dark": ("Dark", "deep charcoal with restrained warm accents"),
    "luxury": ("Luxury", "refined ivory with subtle bronze detailing"),
    "dark-luxury": ("Dark luxury", "charcoal paint with restrained bronze details"),
    "tropical": ("Tropical", "sunlit earth tones and airy natural finishes"),
    "modern": ("Modern", "crisp neutral contrasts and simple contemporary detailing"),
    "scandinavian": ("Scandinavian", "soft whites and pale natural tones"),
    "japandi": ("Japandi", "warm greige and quiet natural textures"),
    "industrial": ("Industrial", "concrete tones with restrained dark metal accents"),
    "mediterranean": ("Mediterranean", "soft ivory with warm terracotta accents"),
}
THEMES = {
    "residential": {
        "warm-modern": ("Warm modern", "warm neutrals with understated detailing"),
        "minimal": ("Minimal", "light neutrals with simple restrained detailing"),
        "natural": ("Natural contemporary", "earth tones with balanced natural textures"),
        "classic": ("Understated classic", "timeless cream with subtle classical surface detailing"),
        **EXTRA_THEMES,
    },
    "commercial": {
        "retail": ("Modern retail", "polished neutral contrasts and crisp display detailing"),
        "corporate": ("Corporate contemporary", "professional neutrals with precise restrained detailing"),
        "hospitality": ("Warm hospitality", "inviting warm tones and refined surface detailing"),
        "minimal": ("Minimal", "clean neutral surfaces with restrained detailing"),
        **EXTRA_THEMES,
    },
}

# These concern the central building's opaque facade, not sky, glazing or paving.
PALETTES = {
    "auto": ("Match the selected theme", ""),
    "warm-neutral": ("Warm ivory, sand and greige", "warm ivory, sand and greige"),
    "cool-neutral": ("Off-white and soft grey", "off-white and soft grey"),
    "earthy": ("Sand and terracotta", "sand and restrained terracotta"),
    "sage": ("Cream and sage green", "cream and muted sage green"),
    "coastal": ("White and soft blue", "chalk white and soft blue"),
    "charcoal": ("Charcoal and warm grey", "charcoal and warm grey"),
    "monochrome": ("White and graphite", "white and graphite grey"),
}
THEME_PALETTES = {
    "warm-modern": "warm-neutral", "minimal": "cool-neutral", "natural": "earthy", "classic": "warm-neutral",
    "retail": "cool-neutral", "corporate": "monochrome", "hospitality": "warm-neutral",
    "dark": "charcoal", "luxury": "warm-neutral", "dark-luxury": "charcoal", "tropical": "sage",
    "modern": "monochrome", "scandinavian": "warm-neutral", "japandi": "warm-neutral",
    "industrial": "cool-neutral", "mediterranean": "earthy",
}
FINISHES = {
    "auto": ("Let the model choose", ""),
    "matte": ("Matte", "matte walls and low-sheen accents"),
    "satin": ("Soft satin", "satin walls and softly polished accents"),
    "gloss": ("Gloss accents with matte main walls", "matte walls and glossy accent panels"),
}
FACADE_BALANCE = "Paint/plaster defines the design; products replace only its wood and stone accents."


def surface_choices(building_type, theme, palette="auto", finish="matte"):
    if building_type not in THEMES or theme not in THEMES[building_type]:
        raise ValueError("Choose a theme from the selected building type")
    if palette not in PALETTES or finish not in FINISHES:
        raise ValueError("Choose a listed paint palette and surface finish")
    resolved = THEME_PALETTES[theme] if palette == "auto" else palette
    return resolved, PALETTES[resolved][1], FINISHES[finish][1]


def normalize_name(name):
    if not isinstance(name, str):
        raise ValueError("The sign name must be text")
    name = " ".join(name.split())
    if len(name) > 40 or len(name.split()) > 6:
        raise ValueError("Keep the sign name to 40 characters and 6 words or fewer")
    return name


def _design_brief(building_type, theme, option, subtype=None, business_name=None, palette="auto", finish="matte"):
    if building_type not in BUILDING_SUBTYPES:
        raise ValueError("Choose residential or commercial")
    subtype = subtype or DEFAULT_SUBTYPES[building_type]
    if subtype not in BUILDING_SUBTYPES[building_type] or option not in (1, 2):
        raise ValueError("Choose a valid building subtype and option")
    _, colors, sheen = surface_choices(building_type, theme, palette, finish)
    label, detail = BUILDING_SUBTYPES[building_type][subtype]
    label = label.split(" / ")[0].lower()
    variation = "Vertical accents." if option == 1 else "Entrance-focused accents."
    name = normalize_name(business_name or "")
    signage = ""
    if name:
        quoted = json.dumps(name, ensure_ascii=False)
        signage = f" Plain signboard text: {quoted}." if building_type == "commercial" else f" Entrance nameplate: {quoted}."
    return (f"Create a new photorealistic {label} facade in <image1>: {THEMES[building_type][theme][0]}; "
            f"{colors}; {sheen}. {detail.capitalize()}. {variation}{signage}")


def design_prompt(building_type, theme, option, subtype=None, business_name=None, palette="auto", finish="matte"):
    """Legacy v8 prompt, retained for unfinished saved projects only."""
    brief = _design_brief(building_type, theme, option, subtype, business_name, palette, finish)
    return (f"{brief} Compose mostly painted/plastered color blocks, subtle trim, grooves and facade lighting, "
            f"with small generic wood and stone accents. {STRUCTURE} {NO_LOGOS}")


def elevation_prompt(building_type, theme, subtype=None, business_name=None, palette="auto", finish="auto"):
    """Same free design brief for both seeds; no prescribed layout or materials."""
    _design_brief(building_type, theme, 1, subtype, business_name, palette, finish)  # Validate.
    subtype = subtype or DEFAULT_SUBTYPES[building_type]
    label = BUILDING_SUBTYPES[building_type][subtype][0].split(" / ")[0].lower()
    # Auto leaves color choice to the model; do not inject the old fixed theme palette.
    color = "" if palette == "auto" else f" Colors: {PALETTES[palette][1]}."
    sheen = "" if finish == "auto" else f" Finish: {FINISHES[finish][0].lower()}."
    name = normalize_name(business_name or "")
    sign = ""
    if name:
        title = "Plain signboard text" if building_type == "commercial" else "Entrance nameplate"
        sign = f" {title}: {json.dumps(name, ensure_ascii=False)}."
    return (f"Create a front elevation design for this {building_type} {label} in a {THEMES[building_type][theme][0].lower()} theme."
            f"{color}{sheen}{sign} Finish all visible facade surfaces as one coherent, buildable design. {DESIGN_STRUCTURE} {PHOTO_EDIT} {NO_LOGOS}")


def direct_design_prompt(building_type, theme, wood_count, marble_count, subtype=None,
                         business_name=None, palette="auto", finish="auto"):
    """A complete design from the cleaned building plus catalogue references, in one pass."""
    brief = elevation_prompt(building_type, theme, subtype, business_name, palette, finish)
    product_prompt(wood_count, marble_count)  # Validate counts without inheriting replacement-only instructions.
    woods = ", ".join(f"<image{i}>" for i in range(2, 2 + wood_count))
    marbles = ", ".join(f"<image{i}>" for i in range(2 + wood_count, 2 + wood_count + marble_count))
    return (brief.replace("this ", "the ", 1).replace(" theme.", " theme in <image1>.", 1)
            .replace("Finish all visible facade surfaces as one coherent, buildable design.", "Complete all facade finishes.")
            + f" Use woods {woods} and marbles {marbles} where suitable alongside paint, plaster and ACP. "
              "Choose complementary accents; no coverage quota or full cladding. Match sample grain and veins; omit labels.")


def material_prompt(wood_count=1, marble_count=1):
    """Apply one option's materials to its matching design; no new design brief."""
    if min(wood_count, marble_count) < 1 or wood_count + marble_count > 15:
        raise ValueError("Use at least one wood and one marble, up to 15 products total")
    woods = ", ".join(f"<image{i}>" for i in range(2, 2 + wood_count))
    marbles = ", ".join(f"<image{i}>" for i in range(2 + wood_count, 2 + wood_count + marble_count))
    return (f"Use woods {woods} and marbles {marbles} as facade accents on <image1>. "
            "Keep its design, painted areas, colors, finishes and signage. Match product grain and veins; omit labels. "
            + STRUCTURE + " " + NO_LOGOS)


SURFACE_POLICY = "Building type and theme guide the design. Products edit existing accents without coverage quotas."


def balanced_elevation_prompt(*args, **kwargs):
    return elevation_prompt(*args, **kwargs)


def balanced_material_prompt(wood_count=1, marble_count=1):
    material_prompt(wood_count, marble_count)  # Validate reference counts.
    woods = ", ".join(f"<image{i}>" for i in range(2, 2 + wood_count))
    marbles = ", ".join(f"<image{i}>" for i in range(2 + wood_count, 2 + wood_count + marble_count))
    return (f"Edit <image1>: replace facade accent finishes using woods {woods} and marbles {marbles}. "
            "Show both wood and marble on suitable existing surfaces, even where no stone is currently present. "
            "Choose complementary samples; not every sample must be used. Match their colors, grain and veins; omit labels. "
            "Keep most walls painted and retain ACP, lighting and signage. No added panels or changed openings. "
            + DESIGN_STRUCTURE + " " + NO_LOGOS)


def product_prompt(wood_count=1, marble_count=1):
    """Pass two replaces finishes within the completed reference design."""
    if min(wood_count, marble_count) < 1 or wood_count + marble_count > 15:
        raise ValueError("Use at least one wood and one marble, up to 15 products total")
    woods = ", ".join(f"<image{i}>" for i in range(2, 2 + wood_count))
    marbles = ", ".join(f"<image{i}>" for i in range(2 + wood_count, 2 + wood_count + marble_count))
    return (f"Replace only wood and stone finishes in <image1> with woods {woods} and marbles {marbles}. "
            "Distribute references within existing accent areas; do not expand them. Match colors, grain and veins; omit labels. "
            "Keep painted/plastered colors, matte/gloss finish, trim, lighting, signage and material boundaries unchanged. "
            + STRUCTURE + " " + NO_LOGOS)


def legacy_direct_prompt(wood_count=1, marble_count=1, business_name=None, *, building_type="residential",
                   theme="warm-modern", subtype=None, palette="auto", finish="matte", option=1):
    """Retain the v7 behavior only for unstarted options in an old project."""
    if min(wood_count, marble_count) < 1 or wood_count + marble_count > 15:
        raise ValueError("Use at least one wood and one marble, up to 15 products total")
    woods = ", ".join(f"<image{i}>" for i in range(2, 2 + wood_count))
    marbles = ", ".join(f"<image{i}>" for i in range(2 + wood_count, 2 + wood_count + marble_count))
    brief = _design_brief(building_type, theme, option, subtype, business_name, palette, finish)
    return (f"{brief} Apply all woods {woods} and marbles {marbles} as distinct visible facade panels. "
            f"Match product colors, grain and veins; omit labels. Use mostly painted plaster with visible product accents. {STRUCTURE} {NO_LOGOS}")

# Add V18 choices without changing saved legacy prompts or the working CLEANUP text.
from .prompts_v18 import install_choices
install_choices()


V22_CLEANUP = (
    "Clean the construction site in the supplied building photograph while keeping the photographed building structurally unchanged.\n\n"
    "Remove temporary construction clutter, workers, scaffolding, loose bricks, debris, equipment, temporary support props, hanging temporary wires and unrelated obstructions.\n\n"
    "Reveal the building's original structural form clearly.\n\n"
    "Preserve all permanent walls, structural columns, beams, slabs, stair structures, parapets, roof edges, floor levels, balconies, door and window openings, and their positions.\n\n"
    "Preserve the original building proportions, camera angle, perspective, distance and framing.\n\n"
    "Keep surrounding environmental context where appropriate, including existing neighboring buildings and established vegetation. Remove only temporary clutter or obstructions that prevent a clear architectural view.\n\n"
    "Keep the ground naturally clean but do not redesign landscaping or reconstruct the building at this stage.\n\n"
    "Do not add new architectural features, cladding, doors, windows, exterior lighting or facade decoration.\n\n"
    "Return one clean, photorealistic photograph of the existing unfinished building without text or watermarks."
)
