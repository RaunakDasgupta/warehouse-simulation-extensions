"""A read-only StageView over a pxr stage: only `warehouse:` properties and each prim's world position are read."""
from pxr import Usd, UsdGeom

from .validator import PrimRecord

PREFIX = "warehouse:"


class UsdStageView:
    def __init__(self, stage):
        self.stage = stage
        self._xforms = UsdGeom.XformCache(Usd.TimeCode.Default())

    def prim(self, path):
        prim = self.stage.GetPrimAtPath(path)
        if not prim or not prim.IsValid():
            return None
        attrs = {a.GetName(): (str(a.GetTypeName()), _plain(a.Get())) for a in prim.GetAttributes() if a.GetName().startswith(PREFIX)}
        rels = {r.GetName(): tuple(str(t) for t in r.GetTargets()) for r in prim.GetRelationships() if r.GetName().startswith(PREFIX)}
        position = None
        if prim.IsA(UsdGeom.Xformable):
            t = self._xforms.GetLocalToWorldTransform(prim).ExtractTranslation()
            position = (float(t[0]), float(t[1]))
        return PrimRecord(str(prim.GetPath()), attrs, rels, position)

    def children(self, path):
        prim = self.stage.GetPrimAtPath(path)
        return [str(c.GetPath()) for c in prim.GetChildren()] if prim else []


def _plain(value):
    """Token arrays come back as Vt arrays; the validator compares plain Python values."""
    return list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
