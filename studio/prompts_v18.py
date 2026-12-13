"""V18 briefs. The proven cleanup text remains in prompts.CLEANUP, unchanged."""

BUILDING_TYPES = {
    'residential': 'Residential', 'commercial': 'Commercial', 'mixed-use': 'Mixed-use',
    'hospitality': 'Hospitality', 'healthcare': 'Healthcare', 'institutional': 'Institutional',
    'industrial': 'Industrial', 'other': 'Other',
}
SUBTYPES = {
    'mixed-use': ['Shops with residences', 'Office with retail', 'Mixed-use building'],
    'hospitality': ['Hotel', 'Restaurant', 'Cafe', 'Resort', 'Guesthouse'],
    'healthcare': ['Clinic', 'Hospital', 'Dental clinic', 'Diagnostic centre'],
    'institutional': ['School', 'College', 'Library', 'Community centre'],
    'industrial': ['Warehouse', 'Factory', 'Workshop', 'Garage'], 'other': ['Other building'],
}
THEMES = {
    'modern': ('Modern', 'clean horizontal and vertical lines, restrained detailing and crisp material junctions'),
    'contemporary': ('Contemporary', 'current, cohesive detailing with subtle texture and balanced contrast'),
    'minimalist': ('Minimalist', 'quiet surfaces, precise joints, restrained accents and a small cohesive palette'),
    'modern-luxury': ('Modern Luxury', 'refined contemporary finishes, elegant accents and understated premium detailing'),
    'ultra-luxury': ('Ultra Luxury', 'exceptional craftsmanship and sophisticated premium finishes without excessive ornament or shine'),
    'traditional': ('Traditional', 'regionally familiar colors and timeless crafted surface detailing within the existing geometry'),
    'industrial': ('Industrial', 'honest textures, carefully finished concrete tones and refined metal detailing'),
    'tropical': ('Tropical', 'airy natural tones, warm textures and light, climate-sensitive surface finishes'),
    'scandinavian': ('Scandinavian', 'light neutral paint, pale natural textures and precise modest detailing'),
    'neo-classical': ('Neo-Classical', 'elegant classical surface trim and restrained balanced ornament within existing structural lines'),
    'brutalist': ('Brutalist', 'deliberate finished concrete textures, strong existing structural lines and restrained accents'),
    'warm-natural': ('Warm Natural', 'warm earthy paint, tactile plaster and harmonious natural accents'),
    'mediterranean': ('Mediterranean', 'warm plaster, soft ivory, terracotta tones and crafted details without altering openings'),
    'art-deco': ('Art Deco', 'geometric finish patterns, elegant metallic details and controlled decorative contrasts'),
    'ai-choice': ('AI Architect Choice', 'choose a cohesive architectural language appropriate to this building and its setting'),
}
PALETTES = {
    'light': ('Light', 'light and airy'), 'warm': ('Warm', 'warm harmonious tones'),
    'neutral': ('Neutral', 'balanced neutrals'), 'dark-premium': ('Dark Premium', 'deep sophisticated tones with restrained highlights'),
    'earthy': ('Earthy', 'earthy natural tones'), 'monochrome': ('Monochrome', 'a coherent monochrome palette'),
    'ai-choice': ('AI Choice', 'an architect-selected harmonious palette'),
}
FINISHES = {'matte': ('Matte', 'matte with natural material sheen'),
            'glossy': ('Glossy', 'controlled glossy accents balanced by calm wall finishes'),
            'mixed': ('Mixed', 'a deliberate mix of matte and glossy finishes')}
VARIATIONS = [
    'Create a refined, elegant and balanced architectural composition with clean lines, harmonious material combinations, sophisticated surface treatments, understated luxury and visually pleasing proportions.',
    'Create a more expressive and distinctive architectural composition using controlled asymmetry, layered nonstructural features, premium material contrasts, elegant vertical or horizontal accent treatments and sophisticated detailing.',
]
MASTER_DESIGN_PROMPT = '''Transform the unfinished building in Image 1 into a fully completed, professionally designed {theme} {building_type} {subtype}.
Finish the entire visible building, including front and side walls, column and beam surfaces, slab and roof edges, parapets, balconies, soffits, exterior ceilings, entrances, existing doors and windows, railings and exterior flooring. Every visible part must look intentionally designed and completely finished, not just clad.
Architectural language: {description}. Use {palette} colors and {finish} finishes.
Choose an appropriate, cohesive mix of exterior paint, textured plaster, wood/HPL, marble/stone, ACP, metal and glass. Use intentional surface distribution, realistic joints and realistic recess shadows. Do not force wood or marble into a percentage or cover every wall with products. Keep doorways and glazing functional.
Photorealistic natural daylight, believable shadows and glass reflections, authentic grain and veins, correct perspective, installation scale and subtle physical imperfections. Avoid CGI, plastic textures, excessive gloss, artificial glow and unrealistic reflections. Respect the selected finish.
Strictly preserve the footprint, dimensions, silhouette, floor count, structural walls, columns, beams, slabs, balconies, roofline, parapet geometry, window and door locations and opening sizes, projections, recesses and camera perspective. No zoom, crop, new floors, enlarged balconies or new permanent volumes. Design through finishes and nonstructural detailing only. No logos, sign text, brand marks or watermarks.
Design direction: {variation}
Show the same building as a professionally completed property.'''


def install_choices():
    from . import prompts as legacy
    for kind, labels in SUBTYPES.items():
        legacy.BUILDING_SUBTYPES[kind] = {label.lower().replace(' ', '-'): (label, 'appropriate complete architectural finishing') for label in labels}
    legacy.BUILDING_SUBTYPES['commercial'].update({'shop': ('Shop', 'cohesive retail finishing'), 'garage': ('Garage', 'practical professional finishing')})
    legacy.DEFAULT_SUBTYPES.update({kind: next(iter(legacy.BUILDING_SUBTYPES[kind])) for kind in BUILDING_TYPES if kind not in legacy.DEFAULT_SUBTYPES})
    for kind in BUILDING_TYPES:
        choices = legacy.THEMES.setdefault(kind, {})
        for key, value in {**legacy.EXTRA_THEMES, "minimal": ("Minimal", "quiet restrained surfaces"), **THEMES}.items():
            choices.setdefault(key, value)
    legacy.PALETTES.update(PALETTES)
    legacy.FINISHES.update(FINISHES)
    for theme in THEMES:
        legacy.THEME_PALETTES.setdefault(theme, 'ai-choice')


def design_prompt(cfg, option):
    from . import prompts as legacy
    if option not in (1, 2):
        raise ValueError('Exactly two options are supported')
    if cfg.get('generation_mode') == 'direct-materials-v19':
        return complete_design_prompt(cfg, option)
    kind, theme = cfg['building_type'], cfg['theme']
    subtype = legacy.BUILDING_SUBTYPES[kind][cfg['subtype']][0]
    title, description = THEMES.get(theme, legacy.THEMES[kind][theme])
    palette = legacy.PALETTES[cfg['palette']][1] or 'an architect-selected harmonious palette'
    finish = legacy.FINISHES[cfg['finish']][1] or 'a deliberate balance of matte and natural sheen'
    return MASTER_DESIGN_PROMPT.format(theme=title, building_type=kind, subtype=subtype,
                                      description=description, palette=palette, finish=finish, variation=VARIATIONS[option-1])


def product_prompt(role):
    return f'''Image 1 is a contextual crop of the approved, completely finished architectural building design. Image 2 is the exact manufacturer product reference.
Replace only the designated existing {role.replace('_', ' ').lower()} surfaces with the actual product appearance in Image 2. Preserve its color, pattern, grain, veins, finish, texture scale and surface characteristics. Maintain realistic installation, perspective, panel joints, natural lighting, shadows and appropriate reflections.
Do not redesign the building, create new material areas or change previously approved products. Preserve windows, doors, balconies, columns, beams, glazing, walls, roofline, lighting, camera position and other materials. Preserve the design exactly outside the intended regions. No text or logos. Create a realistic installed finish, not a pasted transparent texture or a different invented product.'''

DEFAULT_PROMPT = """
Professional photorealistic architectural showcase of the exact building in the
reference image. Create a very slow, smooth lateral camera move from slightly
left to slightly right with a subtle forward push-in. Keep the building itself
stable and unchanged. Preserve the exact facade design, floor count, roofline,
windows, doors, balconies, columns, materials, colors, glass, railings and
architectural proportions. Do not redesign, morph, bend, add or remove any
architectural element. No large orbit and no hallucinated unseen side of the
building. Realistic daylight, natural shadows, stable textures, premium real
estate presentation, no flicker, no warped straight lines.
""".strip()
DEFAULT_NEGATIVE = (
    "building deformation, warped architecture, moving walls, changing windows, "
    "changed facade, added floors, removed floors, geometry morphing, texture flicker, "
    "blurry, low quality, overexposed, text, subtitles"
)


COMPLETE_DESIGN_NEGATIVE = ('zoom, crop, rotated camera, changed perspective, extra floors, enlarged building, '
    'moved columns, moved beams, floating architecture, unfinished construction, bare construction skeleton, '
    'collage, split screen, text, logos, watermarks')


def complete_design_prompt(cfg, option=None):
    from . import prompts as legacy
    kind=cfg['building_type']
    subtype=legacy.BUILDING_SUBTYPES[kind][cfg['subtype']][0]
    theme=legacy.THEMES[kind][cfg['theme']][0]
    if kind in ('commercial','mixed-use'):
        brief=(f'Turn this building skeleton into a complete, buildable {theme} {subtype} commercial building. '
               'Design the architecture of the entire visible building, not just cladding on the frame. '
               'Complete the empty bays with suitable walls, storefront glazing, windows and usable entrances; '
               'design cohesive front and side elevations, parapets, railings, soffits and lighting. ')
    else:
        brief=(f'Create a complete {theme} front elevation for this {subtype} {kind} building. '
               'Finish the entire visible building with cohesive walls, windows, entrances, balconies and lighting. ')
    brief+=('Use balanced paint, plaster, glass and material accents with realistic matte or glossy finishes. '
            'Keep the original footprint, size, floors, columns, beams, slabs and camera angle. '
            'Do not zoom or crop. Photorealistic daylight. No logos, text or watermarks. ')
    if cfg.get('product_selection', {}).get('strategy') == 'two-wood-two-acp-one-marble':
        brief += ('Plan separate primary and secondary wood and ACP panel accents, with a single '
                  'cohesive marble finish and painted walls. Use the existing facade surfaces. ')
    if option==1:brief+='Explore a balanced, refined composition.'
    elif option==2:brief+='Explore a distinctive composition with stronger vertical or horizontal accents.'
    else:brief+='Choose a creative architectural composition. Show one finished building image.'
    return brief


V22_VARIATIONS = {
    1: "Design 1: Create a balanced, refined, and understated architectural composition with harmonious material proportions, precise recessed accents, and an inviting entrance.",
    2: "Design 2: Create a distinctive premium composition with stronger but structurally compatible vertical or horizontal accents, an alternative entrance-finish treatment, and a different nonstructural material distribution.",
}

V22_COMMERCIAL_NOTE = (
    "For commercial properties, complete the appropriate storefront, entrance, glazing and frontage instead. "
    "Never force a residential villa entrance onto a commercial shop."
)

LIGHTING = {
    "daylight": "Photograph in natural daylight consistent with the sky and source shadows. Use one coherent light direction, soft skylight in recesses, contact shadows beneath overhangs and gentle reflected light on soffits. Keep detail in highlights and shade. Recessed fixtures stay off. Avoid glowing edges, bloom, artificial orange casts, plastic gloss and HDR halos.",
    "soft-dusk": (
        "Photograph at early dusk under a gently graded sky with enough ambient light to read shaded surfaces. "
        "Use a few recessed warm downlights and shielded entrance sconces with small light pools fading over nearby surfaces. "
        "Retain natural contrast and contact shadows. Leave parapets, outlines, paving edges and balcony rims unlit. "
        "No glowing borders, halo effects or continuous outline strips."
    ),
}

V22_MASTER_DESIGN_PROMPT = """Transform the unfinished photographed {BUILDING_SUBTYPE} into a completely finished, photorealistic, premium {THEME} architectural building.

The photograph defines the existing structural geometry. Preserve its footprint, number of floors, columns, beams, slab positions, roofline, structural balconies, overall dimensions and camera perspective.

Complete all appropriate unfinished nonstructural architectural areas.

GROUND FLOOR:
The building must have a fully finished ground floor appropriate for its actual use.
{GROUND}

UPPER FLOORS:
Complete every unfinished upper-floor exterior surface.
Create professionally finished walls, windows, balcony railings, glass, soffits, roof fascias, slab edges and architectural detailing where applicable.
Preserve the existing major structural shapes.

ARCHITECTURAL FINISHES:
Create a balanced facade with a few restrained, clearly defined accents on existing solid surfaces.
Keep the main walls smooth and distinct from the accents. Follow the existing scale, joints and recesses.
Do not use massive random cladding slabs.
Do not cover every wall with panels.
Keep generous painted and plastered wall surfaces where architecturally appropriate.

LIGHTING:
{LIGHTING}

BACKGROUND:
Produce a believable, attractive exterior environment.
Keep step edges and risers visible. Use clean paving, an appropriate entrance walkway, restrained landscaping, suitable greenery, natural sky, realistic surrounding context and consistent ambient light.
Preserve the source camera viewpoint and plausible site boundaries.
Do not invent unrelated buildings, oversized gardens or unrealistic streets.

FINAL QUALITY:
The building must look completely finished, attractive, functional, architecturally coherent and photorealistic.
Avoid exposed concrete, missing entrances, unfinished wall sections, distorted openings, random panels and structural changes.
Return one complete photorealistic elevation image with no text or labels."""


RESIDENTIAL_COMPLETION = """For residential buildings, finish unfinished bays between existing structural columns with suitable nonstructural walls, a recognizable main entrance, finished doors, realistic windows, frames, glazing, plaster and architectural finishes.
Do not interpret unfinished structural bays as permanent empty parking or an open stilt floor unless the source or building requirements clearly indicate that purpose.
Create a premium entrance using a practical existing structural bay. Provide a finished doorway, attractive entrance surround and realistic recess shadows."""

USES = {
    "residential":"Respect the actual dwelling layout, private openings and any shared circulation.",
    "commercial":"Respect the actual business frontage, display glazing and loading access. Keep functional openings clear.",
    "mixed-use":"Respect the different uses of each level and their separate access.",
    "hospitality":"Keep arrival areas, public circulation and guest openings clear.",
    "healthcare":"Preserve public and emergency access, ramps and drop-off clearances.",
    "industrial":"Keep service doors, vents, structural bays and loading clearances unobstructed.",
    "institutional":"Retain public circulation, ramps, openings and existing access points.",
    "other":"Retain the visible use and access of the photographed building."
}

# Surface roles are conditional. No shape, ground level, fixed side or floor is required.
FINISH_TARGETS = {
    "wood": "textured accent faces or recessed linings",
    "acp": "smooth opaque panels or bands",
    "marble": "distinct solid wall accents or returns",
}


def v22_design_prompt(cfg, option):
    from . import prompts as legacy
    if option not in (1, 2):
        raise ValueError("Exactly two options are supported")
    kind = cfg["building_type"]
    subtype = legacy.BUILDING_SUBTYPES[kind][cfg["subtype"]][0]
    theme_title = THEMES.get(cfg["theme"], legacy.THEMES[kind][cfg["theme"]])[0]
    # The 2511 stage is an architectural completion. Only Qwen 2.1 knows the catalogue.
    if kind == "residential":
        ground = RESIDENTIAL_COMPLETION
    elif kind == "commercial":
        ground = V22_COMMERCIAL_NOTE
    else:
        ground = ("Finish incomplete doors, frames, windows, glazing and surrounds as appropriate. "
                  "Preserve functional open bays and access routes.")
    prompt = V22_MASTER_DESIGN_PROMPT.format(
        THEME=theme_title, BUILDING_SUBTYPE=subtype, GROUND=ground+" "+USES[kind],
        LIGHTING=LIGHTING[cfg.get("lighting_mode", "daylight")])
    extras = []
    palette_key = cfg.get("palette", "auto")
    if palette_key != "auto":
        palette_desc = legacy.PALETTES.get(palette_key, ("", ""))[1]
        if palette_desc:
            extras.append(f"Selected color palette: {palette_desc}.")
    finish_key = cfg.get("finish", "auto")
    if finish_key != "auto":
        finish_desc = legacy.FINISHES.get(finish_key, ("", ""))[1]
        if finish_desc:
            extras.append(f"Desired surface finish: {finish_desc}.")
    extras.append(V22_VARIATIONS[option])
    return prompt + "\n\n" + "\n".join(extras)


from enum import Enum


class MaterialAction(str, Enum):
    REPLACE = "replace"
    PRESERVE = "preserve"
    CONVERT_TO_PAINT = "convert_to_paint"


def v22_single_pass_material_prompt(
    assignments,
    *,
    unselected_action=MaterialAction.PRESERVE,
    protected_regions=None,
):
    """Short edit instructions; only validated spatial noun phrases may enter conditioning."""
    if isinstance(unselected_action, str):
        unselected_action = MaterialAction(unselected_action)

    surfaces = {"wood": "existing decorative wood cladding", "acp": "existing solid colour cladding sheets", "marble": "existing vertical marble or stone cladding"}
    edits = []
    selected = set()
    for index, item in enumerate(assignments, 2):
        family = (item.get("family") or item["role"].split()[-1]).lower()
        family = "marble" if family == "accent" else family
        if family not in surfaces or family in selected:
            raise ValueError("Unsupported or duplicate material family")
        selected.add(family)
        from .material_contract import safe_location
        hints = []
        raw = item.get("architectural_location")
        if item.get("location_source") == "vision" and isinstance(raw,str):
            for part in raw.split(";"):
                hint = safe_location(part.strip().removesuffix(' only'))
                if hint and hint not in hints:
                    hints.append(hint)
                    if len(hints) == 8:
                        break
        # Hints supplement the whole family. One found panel must never limit the edit.
        locations = " (" + ", ".join(hints) + ")" if hints else ""
        if family == "wood":
            edits.append(f"Replace only existing decorative wood cladding{locations} with <image{index}>. Follow grain on slats, soffits, returns and gatepost facings. Otherwise use one recessed accent.")
        else:
            name = "solid colour sheets" if family == "acp" else "marble finish"
            target = FINISH_TARGETS[family] + locations
            edits.append(f"Apply <image{index}> as {name} on {target}.")
        if family == "wood" and not hints:
            from .facade import POSITIONS
            positions = [name for name in POSITIONS if name in item.get("inspect_grain", [])]
            if positions:
                edits.append("Check " + ", ".join(positions) + " for matching grain before editing.")
    if unselected_action == MaterialAction.CONVERT_TO_PAINT:
        edits.extend(f"Use matching exterior paint on {surface}." for family, surface in surfaces.items() if family not in selected)
    if not edits:
        return "Keep <image1> unchanged as a single full-frame architectural photograph."
    return " ".join(["Edit <image1> in place. Cover every matching panel.", *edits,
                     "Use distinct opaque accents. Match colour, texture, perspective and shadows. Preserve broad painted walls, steps, paving and driveways. Keep all other surfaces, gate leaves, lamps, doors, windows, geometry and lighting unchanged. No text."])

V22_MATERIAL_NEGATIVE = "text, captions, annotations, poster, collage, white margins, changed building geometry, changed camera framing"
