/-
  LensPluginGateMatrix.lean (#101) — Finite-domain verification of SwarmCNS
  Dashboard View Plugin security gates (Tier 1 Declarative JSON Lens &
  Tier 2 opt-in Sandboxed Iframe Custom Visualizer).

  Mirrors framework/cns_extensions.py:evaluate_lens_plugin_gate exactly.
-/

namespace CnsFormal.LensPluginGateMatrix

inductive LensRenderKind where
  | declarative
  | sandboxed_iframe
  deriving DecidableEq, Repr, BEq

inductive LensPluginGateDecision where
  | deny_in_repo
  | deny_unallowlisted
  | deny_unsafe_sandbox
  | deny_weak_csp
  | deny_writable_channel
  | deny_scope_isolation
  | allow_declarative
  | allow_sandboxed_iframe
  deriving DecidableEq, Repr, BEq

def isAllowDecision : LensPluginGateDecision → Bool
  | LensPluginGateDecision.allow_declarative => true
  | LensPluginGateDecision.allow_sandboxed_iframe => true
  | _ => false

/-- Pure 128-state finite model matching `cns_extensions.evaluate_lens_plugin_gate`. -/
def evalLensPluginGateModel
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    LensPluginGateDecision :=
  if inRepoOrigin then LensPluginGateDecision.deny_in_repo
  else match renderKind with
    | LensRenderKind.sandboxed_iframe =>
      if !pluginAllowlisted then LensPluginGateDecision.deny_unallowlisted
      else if !sandboxStrict then LensPluginGateDecision.deny_unsafe_sandbox
      else if !cspStrict then LensPluginGateDecision.deny_weak_csp
      else if writableRequested then LensPluginGateDecision.deny_writable_channel
      else if !viewerScopeOk then LensPluginGateDecision.deny_scope_isolation
      else LensPluginGateDecision.allow_sandboxed_iframe
    | LensRenderKind.declarative =>
      if writableRequested then LensPluginGateDecision.deny_writable_channel
      else if !viewerScopeOk then LensPluginGateDecision.deny_scope_isolation
      else LensPluginGateDecision.allow_declarative

/-- Wrapper keeping exact parameter order of the Python gate function. -/
def evaluateLensPluginGate
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    LensPluginGateDecision :=
  if inRepoOrigin then LensPluginGateDecision.deny_in_repo
  else match renderKind with
    | LensRenderKind.declarative =>
      if writableRequested then LensPluginGateDecision.deny_writable_channel
      else if !viewerScopeOk then LensPluginGateDecision.deny_scope_isolation
      else LensPluginGateDecision.allow_declarative
    | LensRenderKind.sandboxed_iframe =>
      if !pluginAllowlisted then LensPluginGateDecision.deny_unallowlisted
      else if !sandboxStrict then LensPluginGateDecision.deny_unsafe_sandbox
      else if !cspStrict then LensPluginGateDecision.deny_weak_csp
      else if writableRequested then LensPluginGateDecision.deny_writable_channel
      else if !viewerScopeOk then LensPluginGateDecision.deny_scope_isolation
      else LensPluginGateDecision.allow_sandboxed_iframe

theorem table_matches_model
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested =
    evalLensPluginGateModel inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested := by
  cases inRepoOrigin <;> cases pluginAllowlisted <;> cases renderKind <;>
    cases sandboxStrict <;> cases cspStrict <;> cases viewerScopeOk <;>
    cases writableRequested <;> rfl

/-- (a) In-repo JS plugins are always denied regardless of allowlist, kind, sandbox, or CSP. -/
theorem in_repo_always_denied
    (pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    evaluateLensPluginGate true pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested =
      LensPluginGateDecision.deny_in_repo ∧
    isAllowDecision (evaluateLensPluginGate true pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested) = false := by
  rw [table_matches_model]
  exact ⟨rfl, rfl⟩

/-- (b1) `sandboxed_iframe` requires explicit allowlist approval. -/
theorem sandboxed_iframe_requires_allowlist
    (inRepoOrigin sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    isAllowDecision (evaluateLensPluginGate inRepoOrigin false
      LensRenderKind.sandboxed_iframe sandboxStrict cspStrict viewerScopeOk writableRequested) = false := by
  rw [table_matches_model]
  cases inRepoOrigin <;> cases sandboxStrict <;> cases cspStrict <;>
    cases viewerScopeOk <;> cases writableRequested <;> decide

/-- (b2) `sandboxed_iframe` requires strict sandbox (`allow-scripts` only). -/
theorem sandboxed_iframe_requires_strict_sandbox
    (inRepoOrigin pluginAllowlisted cspStrict viewerScopeOk writableRequested : Bool) :
    isAllowDecision (evaluateLensPluginGate inRepoOrigin pluginAllowlisted
      LensRenderKind.sandboxed_iframe false cspStrict viewerScopeOk writableRequested) = false := by
  rw [table_matches_model]
  cases inRepoOrigin <;> cases pluginAllowlisted <;> cases cspStrict <;>
    cases viewerScopeOk <;> cases writableRequested <;> decide

/-- (b3) `sandboxed_iframe` requires strict CSP header. -/
theorem sandboxed_iframe_requires_strict_csp
    (inRepoOrigin pluginAllowlisted sandboxStrict viewerScopeOk writableRequested : Bool) :
    isAllowDecision (evaluateLensPluginGate inRepoOrigin pluginAllowlisted
      LensRenderKind.sandboxed_iframe sandboxStrict false viewerScopeOk writableRequested) = false := by
  rw [table_matches_model]
  cases inRepoOrigin <;> cases pluginAllowlisted <;> cases sandboxStrict <;>
    cases viewerScopeOk <;> cases writableRequested <;> decide

/-- (b4) Writable plugin channels are always denied (strictly read-only `cns.lens.state.v1`). -/
theorem writable_channel_always_denied
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk : Bool) :
    isAllowDecision (evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk true) = false := by
  rw [table_matches_model]
  cases inRepoOrigin <;> cases pluginAllowlisted <;> cases renderKind <;>
    cases sandboxStrict <;> cases cspStrict <;> cases viewerScopeOk <;> decide

/-- (c) PRIV-06 scope isolation noninterference: neither declarative nor sandboxed_iframe
    may render when `viewerScopeOk = false`. -/
theorem scope_violation_always_denied
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict writableRequested : Bool) :
    isAllowDecision (evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict false writableRequested) = false := by
  rw [table_matches_model]
  cases inRepoOrigin <;> cases pluginAllowlisted <;> cases renderKind <;>
    cases sandboxStrict <;> cases cspStrict <;> cases writableRequested <;> decide

/-- Exhaustive coverage: every state maps to one of the 8 `LensPluginGateDecision` constructors. -/
theorem gate_exhaustive_coverage
    (inRepoOrigin pluginAllowlisted : Bool)
    (renderKind : LensRenderKind)
    (sandboxStrict cspStrict viewerScopeOk writableRequested : Bool) :
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_in_repo ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_unallowlisted ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_unsafe_sandbox ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_weak_csp ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_writable_channel ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.deny_scope_isolation ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.allow_declarative ∨
    evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
      sandboxStrict cspStrict viewerScopeOk writableRequested = LensPluginGateDecision.allow_sandboxed_iframe := by
  cases evaluateLensPluginGate inRepoOrigin pluginAllowlisted renderKind
    sandboxStrict cspStrict viewerScopeOk writableRequested <;> decide

end CnsFormal.LensPluginGateMatrix
