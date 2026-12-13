from pathlib import Path
APP_DIR = Path(__file__).resolve().parent

def sampling_nodes(workflow):
    """Resolve sampler roles from links rather than trusting exported node numbers."""
    samplers={key:value for key,value in workflow.items() if value['class_type']=='WanVideoSampler'}
    low=[key for key,value in samplers.items() if isinstance(value['inputs'].get('samples'),list)
         and value['inputs']['samples'][0] in samplers]
    if len(samplers)!=2 or len(low)!=1:raise ValueError('Expected one high/low WAN sampler chain')
    low=low[0];high=samplers[low]['inputs']['samples'][0]
    return high,low
