# condoreco-maps

Programma delle mappe per i post Instagram di Condoreco.
Il Map Creator (agente nella stanza agents.condoreco.com) scrive una ricetta in `jobs/map-generic/recipes/`;
il push fa partire il workflow, che scarica il dataset pubblico, fa i conti per quartiere e disegna la mappa in `jobs/map-generic/out/<id>/`.
