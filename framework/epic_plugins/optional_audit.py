"""Enable evidence validation only for explicitly installed audit registries."""
import audit_state
import cns_config
def installed(epic): return cns_config.resolve_epic_subdir(epic.root, 'audit').exists()
def run(epic,cards,rep):
    if installed(epic): rep.errors.extend('audit state: '+e for e in audit_state.validate(epic,cards))
def generated_files(epic,cards): return audit_state.generated_files(epic,cards) if installed(epic) else {}
def brief_section(epic,card,cards): return audit_state.brief_section(epic,card,cards) if installed(epic) else ''
