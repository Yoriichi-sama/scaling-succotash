"""ComfyUI API graphs based on the official 2511 and 2.1 native nodes."""
from .prompts import IMAGE_NEGATIVE


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def edit_graph(image, prompt, seed, width, height, prefix, steps=25, negative=IMAGE_NEGATIVE, denoise=1.0):
    if type(denoise) not in (int, float) or not 0 < denoise <= 1:
        raise ValueError("Denoise strength must be greater than zero and at most one")
    graph = {
        "1": node("UNETLoader", unet_name="qwen_image_edit_2511_bf16.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name="qwen_2.5_vl_7b_fp8_scaled.safetensors", type="qwen_image", device="default"),
        "3": node("VAELoader", vae_name="qwen_image_vae.safetensors"),
        "4": node("LoadImage", image=image),
        "5": node("ImageScale", image=["4", 0], upscale_method="lanczos", width=width, height=height, crop="disabled"),
        "6": node("TextEncodeQwenImageEditPlus", clip=["2", 0], vae=["3", 0], image1=["5", 0], prompt=prompt),
        "7": node("TextEncodeQwenImageEditPlus", clip=["2", 0], vae=["3", 0], image1=["5", 0], prompt=negative),
        "8": node("VAEEncode", pixels=["5", 0], vae=["3", 0]),
        "9": node("ModelSamplingAuraFlow", model=["1", 0], shift=3.1),
        "10": node("CFGNorm", model=["9", 0], strength=1.0),
        "11": node("KSampler", model=["10", 0], positive=["6", 0], negative=["7", 0], latent_image=["8", 0],
                   seed=seed, steps=steps, cfg=4.0, sampler_name="euler", scheduler="simple", denoise=denoise),
        "12": node("VAEDecode", samples=["11", 0], vae=["3", 0]),
        "13": node("SaveImage", images=["12", 0], filename_prefix=prefix),
    }
    return graph


def reference_graph(image, prompt, seed, prefix, steps=25, precision="bf16", cache_device="auto", *, cfg=1.0, negative_prompt="", cache_dtype="default"):
    """Native Qwen 2.1 image graph; INT8 is only for legacy saved projects."""
    if precision not in ("bf16", "int8_convrot"):
        raise ValueError("Unsupported Qwen 2.1 precision")
    if cache_device not in ("auto", "gpu", "cpu", "off"):
        raise ValueError("Unsupported Qwen 2.1 cache device")
    return {
        "1": node("UNETLoader", unet_name=f"qwen_image_2.1_{precision}.safetensors", weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=f"qwen3vl_8b_{precision}.safetensors", type="qwen_image", device="default"),
        "3": node("VAELoader", vae_name="qwen_image_2.1_vae_bf16.safetensors"),
        "4": node("LoadImage", image=image),
        "7": node("TextEncodeQwenImage21", **{
            "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt, "negative_prompt": negative_prompt, "resolution": 0,
            "images.image_1": ["4", 0],
        }),
        "8": node("QwenImage21Cache", model=["1", 0], device=cache_device, dtype=cache_dtype),
        # The node returns an EMPTY latent at the first reference's canvas size.
        "9": node("KSampler", model=["8", 0], positive=["7", 0], negative=["7", 1], latent_image=["7", 2],
                  seed=seed, steps=steps, cfg=cfg, sampler_name="euler", scheduler="simple", denoise=1.0),
        "10": node("VAEDecode", samples=["9", 0], vae=["3", 0]),
        "11": node("SaveImage", images=["10", 0], filename_prefix=prefix),
    }


def product_graph(image, wood, marble, prompt, seed, prefix, steps=25, precision="bf16", source_denoise=None, cache_device="auto"):
    wood = [wood] if isinstance(wood, str) else list(wood)
    marble = [marble] if isinstance(marble, str) else list(marble)
    if not wood or not marble or len(wood) + len(marble) > 15:
        raise ValueError("Qwen 2.1 accepts a reference design plus up to 15 products")
    graph = reference_graph(image, prompt, seed, prefix, steps, precision, cache_device)
    if source_denoise is not None:
        if type(source_denoise) not in (int, float) or not 0 < source_denoise <= 1:
            raise ValueError("Source denoise strength must be greater than zero and at most one")
        # Partial denoising needs the actual design latent, not the encoder's empty canvas.
        # First input is already padded to multiples of 32; reference resolution stays 0.
        graph["studio_source_latent"] = node("VAEEncode", pixels=["4", 0], vae=["3", 0])
        graph["9"]["inputs"].update(latent_image=["studio_source_latent", 0], denoise=source_denoise)
    graph["5"] = node("LoadImage", image=wood[0])
    graph["6"] = node("LoadImage", image=marble[0])
    # Stable order: completed reference design, every wood, every marble.
    refs = ["5"]
    for index, path in enumerate(wood[1:] + marble[1:], 20):
        graph[str(index)] = node("LoadImage", image=path)
    refs += [str(i) for i in range(20, 20 + len(wood) - 1)]
    refs += ["6"] + [str(i) for i in range(20 + len(wood) - 1, 20 + len(wood) + len(marble) - 2)]
    for index, ref in enumerate(refs, 2):
        graph["7"]["inputs"][f"images.image_{index}"] = [ref, 0]
    return graph


def required_classes():
    """Image-stage prerequisites."""
    graphs = [edit_graph("x.png", "test", 1, 512, 512, "check"),
              reference_graph("x.png", "test", 1, "check"),
              product_graph("x.png", "w.png", "m.png", "test", 1, "check")]
    return sorted({value["class_type"] for graph in graphs for value in graph.values()})


def v18_edit_graph(image, prompt, seed, width, height, prefix, *, cleanup=False, precision='bf16', steps=40):
    if precision not in ('fp32', 'bf16'):
        raise ValueError('2511 precision must be fp32 or bf16; BF32 is not a format')
    from .prompts import DESIGN_NEGATIVE
    graph = edit_graph(image, prompt, seed, width, height, prefix, steps=25 if cleanup else steps,
                       negative=IMAGE_NEGATIVE if cleanup else DESIGN_NEGATIVE)
    graph['1'] = node('StudioPrecisionLoader', unet_name='qwen_image_edit_2511_bf16.safetensors', precision=precision)
    instrument(graph, '4', '13', prefix, seed)
    return graph


def v18_product_graph(image, product, prompt, seed, prefix):
    graph = reference_graph(image, prompt, seed, prefix, steps=50, precision='bf16', cache_device='off')
    graph['1'] = node('StudioPrecisionLoader', unet_name='qwen_image_2.1_bf16.safetensors', precision='bf16')
    graph['5'] = node('LoadImage', image=product)
    graph['7']['inputs']['images.image_2'] = ['5', 0]
    instrument(graph, '4', '11', prefix, seed)
    return graph


def instrument(graph, load_node, save_node, stage, seed):
    samplers = [item for item in graph.values() if item['class_type'] == 'KSampler']
    if len(samplers) == 1:
        # Instrument at the sampling boundary, not on the shared source image.
        # Unchanged image scaling, VAE encoding and negative conditioning remain cacheable.
        sampler = samplers[0]
        graph['studio_stage_input'] = node('StudioSamplerInput', latent=sampler['inputs']['latent_image'], stage=stage, seed=seed)
        sampler['inputs']['latent_image'] = ['studio_stage_input', 0]
    else:
        # Preserve the existing WAN graph's image-based instrumentation.
        for item in graph.values():
            for key, value in list(item['inputs'].items()):
                if value == [load_node, 0]: item['inputs'][key] = ['studio_stage_input', 0]
        graph['studio_stage_input'] = node('StudioStageInput', image=[load_node, 0], stage=stage, seed=seed)
    graph['studio_telemetry'] = node('StudioTelemetryImage', image=graph[save_node]['inputs']['images'], stage=stage)
    graph[save_node]['inputs']['images'] = ['studio_telemetry', 0]


def direct_material_graph(image, references, prompt, seed, prefix, steps=45):
    if not 1 <= len(references) <= 15:
        raise ValueError('Use 1 to 15 product references plus the building image')
    graph=reference_graph(image,prompt,seed,prefix,steps=steps,precision='bf16',cache_device='off')
    graph['1']=node('StudioPrecisionLoader',unet_name='qwen_image_2.1_bf16.safetensors',precision='bf16')
    for index, reference in enumerate(references,2):
        key=f'product_ref_{index}'
        graph[key]=node('LoadImage',image=reference)
        graph['7']['inputs'][f'images.image_{index}']=[key,0]
    instrument(graph,'4','11',prefix,seed)
    return graph


def paired_design_graph(image, prompt, seed, width, height, prefix, steps=80):
    """Two noise samples in one shared-model batch, not two queued samplers."""
    graph=v18_edit_graph(image,prompt,seed,width,height,prefix,precision='bf16',steps=steps)
    from .prompts_v18 import COMPLETE_DESIGN_NEGATIVE
    graph['7']['inputs']['prompt']=COMPLETE_DESIGN_NEGATIVE
    graph['design_batch']=node('RepeatLatentBatch',samples=['8',0],amount=2)
    graph['studio_stage_input']['inputs']['latent']=['design_batch',0]
    # SaveImage emits the decoded images separately, in batch-index order.
    return graph


def qwen21_dynamic_shift(width, height):
    """Compute Qwen 2.1 Diffusers-reference dynamic flow-matching shift mu from target canvas dimensions."""
    tokens = (int(width) / 16.0) * (int(height) / 16.0)
    return round(0.5 + (0.4 * (tokens - 256.0)) / (8192.0 - 256.0), 4)


def v22_material_pass_graph(
    image,
    references,
    prompt,
    seed,
    prefix,
    steps=40,
    *,
    cfg=1.0,
    negative_prompt="",
    use_source_latent=False,
    source_denoise=0.85,
    cache_device="off",
    cache_dtype="default",
    shift_mode="fixed",
    canvas_size=None,
):
    """Qwen Image 2.1 BF16 category-pass graph with optional source-latent init and CFG/negative conditioning."""
    if not 0 <= len(references) <= 15:
        raise ValueError("Use 0 to 15 product references plus the building image")
    if use_source_latent:
        if type(source_denoise) not in (int, float) or not 0 < source_denoise <= 1.0:
            raise ValueError("source_denoise must be > 0 and <= 1.0")
    graph = reference_graph(
        image,
        prompt,
        seed,
        prefix,
        steps=steps,
        precision="bf16",
        cache_device=cache_device,
        cache_dtype=cache_dtype,
        cfg=cfg,
        negative_prompt=negative_prompt,
    )
    graph["1"] = node("StudioPrecisionLoader", unet_name="qwen_image_2.1_bf16.safetensors", precision="bf16")
    if use_source_latent:
        graph["source_latent"] = node("VAEEncode", pixels=["4", 0], vae=["3", 0])
        graph["9"]["inputs"].update(latent_image=["source_latent", 0], denoise=float(source_denoise))
    for index, reference in enumerate(references, 2):
        key = f"product_ref_{index}"
        graph[key] = node("LoadImage", image=reference)
        graph["7"]["inputs"][f"images.image_{index}"] = [key, 0]
    instrument(graph, "4", "11", prefix, seed)
    if shift_mode not in ("fixed", "dynamic"):
        raise ValueError("Unsupported shift mode")
    if shift_mode == "dynamic":
        if use_source_latent and source_denoise < 1.0:
            raise ValueError("Dynamic scheduler + partial source denoise is not validated; use fixed shift")
        if not canvas_size or len(canvas_size) != 2:
            raise ValueError("Dynamic scheduler requires actual model canvas size")
        width, height = map(int, canvas_size)
        prev = graph["9"]["inputs"]
        graph["studio_sigmas"] = node("StudioQwen21SigmaScheduler", steps=steps,
                                      width=width, height=height, mode="dynamic")
        graph["studio_euler"] = node("KSamplerSelect", sampler_name="euler")
        graph["9"] = node("SamplerCustom", model=prev["model"], positive=prev["positive"],
                          negative=prev["negative"], latent_image=prev["latent_image"],
                          add_noise=True, noise_seed=seed, cfg=cfg,
                          sampler=["studio_euler", 0], sigmas=["studio_sigmas", 0])
    return graph


def vae_roundtrip_graph(image, prefix, vae_name="qwen_image_2.1_vae_bf16.safetensors"):
    """VAE-only encode->decode diagnostic graph (zero diffusion) to isolate texture/color loss."""
    return {
        "1": node("VAELoader", vae_name=vae_name),
        "2": node("LoadImage", image=image),
        "3": node("VAEEncode", pixels=["2", 0], vae=["1", 0]),
        "4": node("VAEDecode", samples=["3", 0], vae=["1", 0]),
        "5": node("SaveImage", images=["4", 0], filename_prefix=prefix),
    }
