"""Extract the pinned ShengUfs page-coalescing algorithm, with explicit bounds."""
from pathlib import Path
import hashlib,json
ROOT=Path(__file__).resolve().parent
def function(text,signature):
    start=text.index(signature);at=text.index('{',start);depth=1;end=at+1
    while depth:
        depth+=(text[end]=='{')-(text[end]=='}');end+=1
    return text[start:end]
def header():
    pin=json.loads((ROOT/'upstream/source.json').read_text())
    for name,digest in pin['files'].items():
        if hashlib.sha256((ROOT/'upstream'/name).read_bytes()).hexdigest()!=digest:raise ValueError('Upstream input differs: '+name)
    text=(ROOT/'upstream/RootCommands.h').read_text()
    fn=function(text,'static unsigned hostBuildPrdsToTable (const void *buffer, uint64_t bytes, uint32_t *table)\n{')
    fn=fn.replace('static unsigned hostBuildPrdsToTable (const void *buffer, uint64_t bytes, uint32_t *table)',
                  'template<class Map> static unsigned eldenUfsBuildPrds (const void *buffer, uint64_t bytes, UfsPrd *prd, Map hostDmaAddress)')
    fn=fn.replace('if (table) table[4 * (count - 1) + 3] = prevBytes - 1;',
                  'prd[count - 1].bytes = prevBytes;')
    fn=fn.replace('''      if (table) {
        table[4 * count] = static_cast<uint32_t> (address);
        table[4 * count + 1] = static_cast<uint32_t> (address >> 32);
        table[4 * count + 2] = 0;
        table[4 * count + 3] = 4095U;
      }''',
                  '      prd[count] = { address, 4096U };')
    brace=fn.index('{')+1
    fn=fn[:brace]+'''
  const bool gZeroCopy=true;
  if(!prd || bytes > UINTPTR_MAX - reinterpret_cast<uintptr_t>(buffer)) return 0;
'''+fn[brace:]
    return ('''// SPDX-License-Identifier: BSD-2-Clause-Patent
// Derived from pinned ShengUfs; see upstream/LICENSE and source.json.
#pragma once
#include <stdint.h>
namespace elden_prdt {
struct UfsPrd { uint64_t addr; uint32_t bytes; };
static constexpr unsigned kMaxPrds=64;
static constexpr uint32_t kXferMax=1U<<20,kPrdMax=256U<<10;
'''+fn+'\n}\n').encode()
