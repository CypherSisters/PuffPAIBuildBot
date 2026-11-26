"""One module per Core API route group (01 "Core API"); each has a ``bp`` Blueprint.

A lane edits only its own group files. The full route list is
``contracts/openapi.yaml``.
"""

from . import (addresses, audit, brain, bridge, chat, checklist, consent, dev, events, github, health, knowledge, model, models,
               network, notify, openai_api, owner_apis, packages, pages, people, programs, providers, registry, settings, shutdown, store, theme, tool_servers, toolsmith, ui, vault,
               voice, wizard, you, zones)
from . import routines                     # Majordomo's routines (D169)

ALL = [health, registry, packages, pages, providers, chat, brain, model, models, vault, bridge, consent, audit,
       checklist, events, wizard, settings, you, notify, theme, people, toolsmith, ui, dev, shutdown, knowledge, zones,
       github, owner_apis, addresses, store, tool_servers, openai_api, network, programs, voice]
ALL.append(routines)
from . import outside_ai                   # outside AI apps through puffpai mcp (D184)
ALL.append(outside_ai)
from . import safety                       # what the safety checks after install did (D198)
ALL.append(safety)
from . import connect                      # the look step: what ways in a thing has (D225)
ALL.append(connect)
