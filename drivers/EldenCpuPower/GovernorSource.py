"""Extract the frozen upstream demand policy; do not import its I/O/retry layer."""
from pathlib import Path
import hashlib,json
HERE=Path(__file__).resolve().parent

def policy():
    origin=HERE/'upstream';lock=json.loads((origin/'source.json').read_text(encoding='utf-8'))
    data=(origin/'CpuFreqGovernor.h').read_bytes()
    if hashlib.sha256(data).hexdigest()!=lock['files']['CpuFreqGovernor.h']['sha256']:
        raise ValueError('Frozen upstream governor differs')
    text=data.decode();marker='enum Op : uint8_t { kOpStart, kOpSet, kOpCheck, kOpLimits };'
    if text.count(marker)!=1 or text.count('#include "ScmiPerf.h"')!=1:raise ValueError('Policy boundary differs')
    # Up to this marker is arithmetic and CPU-load conversion. All Control,
    # retry, setLevel/controlCheck and best-effort restore functions follow it.
    pure=text[:text.index(marker)].replace('#include "ScmiPerf.h"','#include "EldenScmiPerf.h"')

    def rep_once(src: str, old: str, new: str, label: str) -> str:
        cnt = src.count(old)
        if cnt != 1:
            raise ValueError(f'GovernorSource {label}: expected 1 match, got {cnt}')
        return src.replace(old, new, 1)

    # C3: Stop touchLift from unconditionally bypassing thermal/heat throttling.
    pure = rep_once(
        pure,
        '    g->capped = limited && (!lifted || (heat & kGpuHeatEmergency) != 0);',
        '    (void)lifted; g->capped = limited;',
        'C3-thermal-lift',
    )
    # C5: Apply rateLimit only to downscaling (t < x->level); allow immediate upscaling.
    pure = rep_once(
        pure,
        '        if (t != x->level && x->rateLimit && x->changed && now - x->changed < x->rateLimit) { t = x->level; why = kWhyHold; }',
        '        if (t < x->level && x->rateLimit && x->changed && now - x->changed < x->rateLimit) { t = x->level; why = kWhyHold; }',
        'C5-asymmetric-ratelimit',
    )
    # C4: Only reset lower bitmap when raising frequency (level > prev); preserve across multi-step downscales.
    pure = rep_once(
        pure,
        '    g->domain[d].level = level;\n    g->domain[d].changed = now ? now : 1;\n    g->domain[d].lower = 0;',
        '    const uint32_t prevLevel = g->domain[d].level;\n    g->domain[d].level = level;\n    g->domain[d].changed = now ? now : 1;\n    if (level > prevLevel) g->domain[d].lower = 0;',
        'C4-preserve-lower-on-drop',
    )
    return (pure+'\n} // namespace cpufreq\n#endif\n').encode()
