# Parts made by others

These are in this repository, unchanged, under their own licences:

| | Where | Licence |
|---|---|---|
| [react-muscle-highlighter](https://www.npmjs.com/package/react-muscle-highlighter) 1.2.0: the drawing of the body | `backend/body_shapes.json` | MIT, © 2024 My Muscle Contributors. The text is in the file. |
| [Chart.js](https://www.chartjs.org) 4.6.3 | `web/static/vendor/chart.umd.min.js` | MIT, © 2014-2026 Chart.js Contributors |
| [marked](https://github.com/markedjs/marked) 18.4.1 | `web/static/vendor/marked.umd.js` | MIT, © 2018-2026 MarkedJS, © 2011-2018 Christopher Jeffrey; Markdown, © 2004 John Gruber |
| [DOMPurify](https://github.com/cure53/DOMPurify) 3.5.1 | `web/static/vendor/purify.min.js` | Apache 2.0 or MPL 2.0, © Cure53 and other contributors. Used here under Apache 2.0. |

The licence texts for the last three are in [web/static/vendor/LICENSES.txt](web/static/vendor/LICENSES.txt).

The Python packages in [backend/requirements.txt](backend/requirements.txt) and the base images (Python and
nginx, on Alpine Linux) are not in this repository. They are downloaded when the images are built, each under
its own licence.
