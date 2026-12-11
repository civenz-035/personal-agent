---
name: civil-calc
description: Civil & structural engineering calculation conventions (SI/metric units, clear assumptions, safety factors).
triggers:
  - beam
  - slab
  - concrete
  - structural
  - kN
  - MPa
  - civil
---

# Civil & Structural Engineering Calculations

1. Use consistent SI/metric units (`kN`, `kN·m`, `MPa`, `mm`, `m`) unless the user explicitly specifies otherwise.
2. State all material properties (`f'c`, `fy`), load combinations, and governing design code assumptions upfront.
3. Show intermediate steps and verify unit consistency using `calculator` for every numerical result.
4. Highlight any limit-state or safety-factor checks that are close to capacity.
