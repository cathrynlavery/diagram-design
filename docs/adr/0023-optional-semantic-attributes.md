# ADR 0023: Optional semantic attributes for SVG interchange

**Status** Proposed
**Date** 2026-12-20

## Context

A drawing can show a zone containing services and arrows. Exporting that drawing to a model requires knowing which marks are services, which marks form a single connector, and where the connector ends. Geometry alone leaves ambiguous cases, especially when two connectors cross.

## Decision

Authors may annotate a single inline SVG with the attributes below. Keep current rendering, accessibility markup, motion and layout conventions unchanged. No scripts or extra data blocks are required. Files without annotations remain valid.

| data-dd-role | Required attributes | Optional information |
| --- | --- | --- |
| node | data-dd-id | data-dd-parent, data-dd-kind, data-dd-icon, data-dd-tags |
| zone | data-dd-id | data-dd-parent, data-dd-kind |
| edge | data-dd-id, data-dd-from, data-dd-to | data-dd-port, data-dd-tags |
| label | data-dd-for | |
| decor | | |

Use a unique, nonempty ID per entity in the file. An edge references two existing nodes. A parent is a node or zone. Parent chains must be acyclic. A label references a node, zone or edge. References may point forward. Kinds and icon names are producer-defined strings. Separate tags with commas. Pair source and target port names with a colon.

```html
<svg viewBox="0 0 240 70">
  <rect data-dd-role="node" data-dd-id="client" x="10" y="10" width="60" height="40"/>
  <path data-dd-role="edge" data-dd-id="call" data-dd-from="client" data-dd-to="api" d="M70 30H150" stroke="black"/>
  <rect data-dd-role="node" data-dd-id="api" x="150" y="10" width="60" height="40"/>
</svg>
```

## Consequences

Readers can preserve topology independently of layout. Editors that duplicate annotated shapes must allocate new IDs and remap references. A partial graph can leave unmarked shapes as ordinary artwork. Ignore unrecognized descriptive fields and treat all attribute values as untrusted text. Run python3 scripts/check_semantics.py drawing.html to check the graph. This optional check makes no claims about appearance or HTML safety.
