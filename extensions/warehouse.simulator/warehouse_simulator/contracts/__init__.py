"""Asset contracts of the architecture deck (slides 111-119) and the Version 8 site register, with a validator.

Pure Python, no Kit: `schema` names every authored `warehouse:` property, `site` reads the Version 8 register
(`config/site_v8.json`), `validator` checks a stage view against both, and `usd_view` adapts a pxr stage to that view.
"""
