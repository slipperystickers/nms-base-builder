"""Shared Blender UI; loaded as a private module by each add-on."""
from . import i18n
import json
import os
import platform
import sys
import time
import uuid
from pathlib import Path
import bpy
from . import icons
from bpy.props import BoolProperty, StringProperty
from .furby_updates import ProcessUpdateClient as UpdateClient

_classes=[]
_client=None
_reporter=None
_restore_errors=None
_diagnostics=None
_error_prompt_open=False

def _online_access_locked():
    return not bpy.app.online_access and bpy.app.online_access_override


def _set_auto_updates(context, enabled):
    """Apply an explicit choice; never enable networking before consent."""
    if not enabled:
        _client.set_auto(False)
        _client.message='Automatic update checks are off.'
        return
    if _online_access_locked():
        raise RuntimeError('Blender was started in offline mode. Restart without --offline-mode to enable updates.')
    previous_online=context.preferences.system.use_online_access
    previous_settings=dict(_client.settings)
    try:
        context.preferences.system.use_online_access=True
        if bpy.ops.wm.save_userpref() != {'FINISHED'}:
            raise RuntimeError('Blender could not save the Online Access preference.')
        _client.set_auto(True)
    except Exception:
        context.preferences.system.use_online_access=previous_online
        _client.settings=previous_settings
        try:bpy.ops.wm.save_userpref()
        except Exception:pass
        raise
    start()


def _show_auto_update_prompt(context):
    if bpy.app.background:
        return False
    def draw(menu, context):
        layout=i18n.localized_layout(menu.layout)
        layout.label(text="Check for BBE updates when Blender opens?")
        layout.label(text="You choose when to download and install each release.")
        layout.label(text="Enables Blender internet access for all add-ons.")
        locked=_online_access_locked()
        if locked:
            layout.separator()
            layout.label(text='Blender was started in offline mode.', **icons.ui_icon('INFO'))
            layout.label(text='Restart without --offline-mode to enable updates.')
        layout.separator()
        row=layout.row(align=True)
        row.operator_context='EXEC_DEFAULT'
        yes=row.row(align=True)
        yes.enabled=not locked
        yes.operator('furby_'+_client.product+'.auto_update_choice',text='Yes',**icons.ui_icon('CHECKMARK')).enabled=True
        row.operator('furby_'+_client.product+'.auto_update_choice',text='No',**icons.ui_icon('X')).enabled=False
    context.window_manager.popup_menu(draw, title='Enable startup update checks?', icon='QUESTION')
    # Dismissal is a No too: show once, and never silently opt a user in.
    _client.set_auto(False)
    _client.message='Automatic update checks are off. Enable them in Updates & Support.'
    return True


def _offer_auto_updates():
    if bpy.app.background or not _client.needs_auto_consent:
        return False
    return _in_viewport(_show_auto_update_prompt)


def _in_viewport(show):
    wm = bpy.context.window_manager
    if wm is None or wm.is_interface_locked or bpy.app.is_job_running('RENDER'):
        return False
    for window in wm.windows:
        if any(op.bl_idname.startswith('TRANSFORM_OT_') for op in getattr(window, 'modal_operators', ())):
            continue
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is not None:
                try:
                    with bpy.context.temp_override(window=window, area=area, region=region):
                        return show(bpy.context)
                except (RuntimeError, AttributeError):
                    return False
    return False


def _restart_file():
    return Path(bpy.utils.user_resource('CONFIG', create=True)) / 'bbe-update-next-launch.txt'


def _take_restart_request():
    path = _restart_file()
    claimed = path.with_suffix(f'.{os.getpid()}.claimed')
    try:
        path.replace(claimed)
    except FileNotFoundError:
        return None
    try:
        return claimed.read_text(encoding='utf-8')
    finally:
        claimed.unlink(missing_ok=True)


def _startup_check():
    # Blender reloads extensions and opens other .blend files in the same process.
    if bpy.app.background or getattr(sys, '_bbe_startup_check_seen', False):
        return
    sys._bbe_startup_check_seen = True
    if not bpy.app.online_access:
        return
    try:
        queued = _take_restart_request()
    except OSError as exc:
        _client.message = f'Could not read the scheduled update: {exc}'
        return
    if queued:
        _client.restart_release = queued
        _client.restart_deadline = time.monotonic() + 60
        _client.start()
    else:
        _client.maybe_check()


def _show_release(context):
    version = _client.result['version']
    def draw(menu, context):
        layout = i18n.localized_layout(menu.layout)
        layout.operator_context = 'EXEC_DEFAULT'
        layout.operator('furby_bbe.download_update', text='Update now', icon='IMPORT')
        layout.operator('furby_bbe.defer_update', text='Install next restart', icon='TIME')
    context.window_manager.popup_menu(draw, title=f'BBE {version} is available', icon='INFO')
    return True


def _check_release_choice():
    from . import update_install
    if bpy.app.background or _client.busy or not bpy.app.online_access:
        return
    release = update_install.release_key(_client)
    if not release or getattr(_client, 'offered_release', None) == release:
        return
    if getattr(_client, 'restart_release', None) == release and update_install.startup_install_safe(_client):
        _client.offered_release = release
        start('download', at_restart=True)
    elif _in_viewport(_show_release):
        # Closing the popup leaves both download and installation untouched.
        _client.offered_release = release


def start(action='check', *, at_restart=False):
    from . import update_install
    if _client.busy:
        return
    if not getattr(bpy.app,'online_access',True):
        _client.message='Allow online access in Blender Preferences to check or download updates.'
        return
    if _client.product == 'bbe':
        if action == 'download':
            release = update_install.release_key(_client)
            if not release:
                return
            _client.approved_release = release
            _client.offered_release = release
            if not at_restart:
                _client.restart_deadline = None
                try:
                    _restart_file().unlink(missing_ok=True)
                except OSError as exc:
                    _client.approved_release = None
                    _client.message = f'Could not clear the scheduled update: {exc}'
                    return
            if _client.downloaded and not getattr(_client, '_install_attempt', None):
                return  # Already downloaded while waiting for startup to finish.
        else:
            _client.approved_release = None
            _client.offered_release = None
            _client.restart_release = None
            _client.result = None
            _client.downloaded = None
    if action == 'download':
        _client.downloaded=None
        _client._install_attempt=None
    _client.start(action)

def register(product, installed, category):
    global _client, _reporter, _restore_errors, _diagnostics, _error_prompt_open
    from .furby_errors import ErrorReporter, guard_blender
    from .blender_diagnostics import DiagnosticClient
    _diagnostics=DiagnosticClient();_error_prompt_open=False
    _reporter=ErrorReporter(product,installed,platform.system()+" / Blender "+bpy.app.version_string)
    if product=='bbe':
        from . import hd_library
        _reporter.context_info=lambda:'Detailed proxy pack: '+('available' if hd_library.available() else 'unavailable')
    _client=UpdateClient(product,installed,require_consent=(product=='bbe'))
    prefix='furby_'+product
    class Check(bpy.types.Operator):
        bl_idname=prefix+'.check_updates';bl_label='Check for updates'
        def execute(self, context):
            start();return {'FINISHED'}
    class Download(bpy.types.Operator):
        bl_idname=prefix+'.download_update';bl_label='Download and install update'
        def execute(self, context):
            start('download');return {'FINISHED'}
    class Defer(bpy.types.Operator):
        bl_idname=prefix+'.defer_update';bl_label='Install next restart'
        def execute(self, context):
            from . import update_install
            release = update_install.release_key(_client)
            if _client.busy or not release:
                return {'CANCELLED'}
            try:
                path = _restart_file()
                temporary = path.with_suffix(f'.{uuid.uuid4().hex}.tmp')
                try:
                    temporary.write_text(release, encoding='utf-8')
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            except OSError as exc:
                self.report({'ERROR'}, f'Could not schedule the update: {exc}')
                return {'CANCELLED'}
            _client.approved_release = None
            _client.offered_release = release
            _client.message = f"BBE {_client.result['version']} is scheduled for the next Blender launch."
            return {'FINISHED'}
    class Auto(bpy.types.Operator):
        bl_idname=prefix+'.auto_updates';bl_label='Check for updates at startup' if product=='bbe' else 'Download and install updates automatically'
        def execute(self, context):
            if _client.require_consent:
                if _client.settings.get('auto_check'):
                    _set_auto_updates(context,False)
                else:
                    _show_auto_update_prompt(context)
                return {'FINISHED'}
            _client.set_auto(not _client.settings.get('auto_check',True))
            if not bpy.app.background and getattr(bpy.app,'online_access',True):_client.maybe_check()
            return {'FINISHED'}
    class AutoChoice(bpy.types.Operator):
        bl_idname=prefix+'.auto_update_choice';bl_label='Automatic update checks'
        enabled: BoolProperty(default=False, options={'HIDDEN','SKIP_SAVE'})
        def execute(self, context):
            try:_set_auto_updates(context,self.enabled)
            except (OSError,RuntimeError) as exc:
                self.report({'ERROR'},str(exc));return {'CANCELLED'}
            return {'FINISHED'}
    class Folder(bpy.types.Operator):
        bl_idname=prefix+'.download_folder';bl_label='Open downloads folder'
        def execute(self, context):
            folder=Path.home()/'Downloads/Furby App Updates';folder.mkdir(parents=True,exist_ok=True)
            bpy.ops.wm.path_open(filepath=str(folder));return {'FINISHED'}
    class Report(bpy.types.Operator):
        bl_idname=prefix+'.support_report';bl_label='Save a support report'
        description: StringProperty(name='What went wrong?',description='Describe the error and the steps to reproduce it',maxlen=12000)
        def invoke(self,context,event):
            return context.window_manager.invoke_props_dialog(self,width=500)
        def draw(self,context):
            i18n.localized_layout(self.layout).prop(self,'description')
            i18n.localized_layout(self.layout).label(text='Saves a local file for you to review. Nothing is sent.')
        def execute(self,context):
            import datetime
            folder=Path.home()/'Downloads/Furby Support Reports';folder.mkdir(parents=True,exist_ok=True)
            now=datetime.datetime.now(datetime.timezone.utc)
            path=folder/(product+'-'+now.strftime('%Y%m%d-%H%M%S-%f')+'.json')
            path.write_text(json.dumps(dict(app=product,version=installed,blender=bpy.app.version_string,
                platform=platform.system(),python=platform.python_version(),createdUtc=now.isoformat(),
                description=self.description),indent=2),encoding='utf-8')
            self.report({'INFO'},'Support report saved to Downloads/Furby Support Reports')
            return {'FINISHED'}
    class Online(bpy.types.Operator):
        bl_idname=prefix+'.online_support';bl_label='Report an issue online'
        def execute(self,context):
            from urllib.parse import urlencode
            query=urlencode(dict(app=product,version=installed,environment=platform.system()+' / Blender '+bpy.app.version_string))
            bpy.ops.wm.url_open(url='https://furiousfurby.com/support/?'+query)
            return {'FINISHED'}
    class ErrorReview(bpy.types.Operator):
        bl_idname=prefix+'.review_diagnostic';bl_label='Review full report'
        payload_json: StringProperty(options={'HIDDEN'})
        def execute(self,context):
            try:
                path=_reporter.save(json.loads(self.payload_json))
                bpy.ops.wm.path_open(filepath=str(path))
            except Exception:
                self.report({'ERROR'},'Could not open the local diagnostic report. Nothing was sent.')
                return {'CANCELLED'}
            return {'FINISHED'}
    class ErrorPrompt(bpy.types.Operator):
        bl_idname=prefix+'.error_report_prompt';bl_label='Send diagnostics to FuriousFurby?'
        payload_json: StringProperty(options={'HIDDEN'})
        def invoke(self,context,event):
            global _error_prompt_open
            if _error_prompt_open or _diagnostics.busy:return {'CANCELLED'}
            if not self.payload_json:self.payload_json=json.dumps(_reporter.latest or {})
            if not json.loads(self.payload_json):
                self.report({'INFO'},'No diagnostic report is available yet.');return {'CANCELLED'}
            _error_prompt_open=True
            try:return context.window_manager.invoke_props_dialog(self,width=630,confirm_text='Send Diagnostics')
            except Exception:
                _error_prompt_open=False
                raise
        def draw(self,context):
            import textwrap
            payload=json.loads(self.payload_json or '{}');l=i18n.localized_layout(self.layout)
            for line in textwrap.wrap(payload.get('title','An app error occurred'),75):l.label(text=line)
            l.label(text='Sends error details, app/Blender versions and proxy-pack availability.')
            l.label(text='Filed as Blender Diagnostics. No login, account, or replies.')
            l.label(text='No project, game save, screenshot or attachment is included.')
            l.label(text='Common personal paths and credentials are redacted; review before sending.')
            box=l.box()
            preview=payload.get('description','').splitlines()
            for line in preview[:5]:
                for part in textwrap.wrap(line,85)[:2]:box.label(text=part)
            l.operator(ErrorReview.bl_idname).payload_json=self.payload_json
            if not getattr(bpy.app,'online_access',False):
                l.label(text='Online Access is off. Enable it in Preferences to send.',icon='INFO')
            if _diagnostics.message:
                for line in textwrap.wrap(_diagnostics.message,80):l.label(text=line)
        def cancel(self,context):
            global _error_prompt_open
            _error_prompt_open=False
        def execute(self,context):
            global _error_prompt_open
            _error_prompt_open=False
            try:
                payload=json.loads(self.payload_json or '{}')
                _reporter.save(payload)
                _diagnostics.start(payload,consent=True,online=bool(getattr(bpy.app,'online_access',False)))
            except Exception as exc:
                self.report({'ERROR'},str(exc));return {'CANCELLED'}
            self.report({'INFO'},_diagnostics.message+' Status is in Updates & Support.')
            return {'FINISHED'}
    def draw_support_controls(layout, context, *, native=False):
        layout.label(text='Installed: '+installed)
        import textwrap
        for line in (textwrap.wrap(_client.message,40) if native else [_client.message]):layout.label(text=line)
        row=layout.row();row.enabled=not _client.busy
        row.operator(Check.bl_idname,text='Check now',**icons.ui_icon('FILE_REFRESH'))
        row=layout.row();row.enabled=not _client.busy and bool((_client.result or {}).get('available'))
        row.operator(Download.bl_idname,**icons.ui_icon('IMPORT'))
        if product == 'bbe' and (_client.result or {}).get('available'):
            row=layout.row();row.enabled=not _client.busy
            row.operator(Defer.bl_idname, **icons.ui_icon('TIME'))
        layout.operator(Auto.bl_idname,text=Auto.bl_label,**icons.ui_icon('CHECKBOX_HLT' if _client.settings.get('auto_check') else 'CHECKBOX_DEHLT'))
        layout.operator(Folder.bl_idname,**icons.ui_icon('FILE_FOLDER'))
        if product == 'bbe':
            layout.label(text='Choose when to install each new release.')
        else:
            layout.label(text='Verified downloads install automatically when Blender is idle.')
        layout.separator();layout.operator(Report.bl_idname,**icons.ui_icon('TEXT'))
        layout.operator(Online.bl_idname,**icons.ui_icon('URL'))
        layout.separator();layout.label(text='Blender Diagnostics')
        row=layout.row();row.enabled=bool(_reporter.latest) and not _diagnostics.busy and not _error_prompt_open
        row.operator(ErrorPrompt.bl_idname,text='Review / Send Last Error')
        if _diagnostics.message:
            for line in (textwrap.wrap(_diagnostics.message,40) if native else [_diagnostics.message]):layout.label(text=line)

    class Panel(bpy.types.Panel):
        bl_idname=prefix.upper()+'_PT_updates';bl_label='Updates & Support'
        bl_space_type='VIEW_3D';bl_region_type='UI';bl_category=category;bl_options={'DEFAULT_CLOSED'}
        def draw_header(self,context):
            from . import icons
            if product == 'bbe':
                from . import sidebar_builder
                sidebar_builder.begin_header(self, context, 'support')
            icons.draw_panel_icon(i18n.localized_layout(self.layout), 'support')
        def draw(self,context):
            if product == 'bbe':
                from . import sidebar_builder
                if sidebar_builder.draw_inline(self, context, 'support', draw_support_controls):
                    return
            draw_support_controls(i18n.localized_layout(self.layout), context, native=True)
    if product=='bbe':
        from .tools_menu import base_builder_menu
        base_builder_menu.bind_sidebar_visibility((Panel,))
    for kind,cls in [('OT_check',Check),('OT_download',Download),('OT_defer',Defer),('OT_auto',Auto),('OT_auto_choice',AutoChoice),('OT_folder',Folder),('OT_report',Report),('OT_online',Online),('OT_error_review',ErrorReview),('OT_error_prompt',ErrorPrompt),('PT_updates',Panel)]:
        cls.__name__=prefix.upper()+'_'+kind
        bpy.utils.register_class(cls);_classes.append(cls)
    _restore_errors=guard_blender(_reporter,__package__)
    if product == 'bbe':
        bpy.app.handlers.load_pre.append(_leave_startup)
        _startup_check()
    elif not bpy.app.background and getattr(bpy.app,'online_access',True):
        _client.maybe_check()
    bpy.app.timers.register(poll,first_interval=.5,persistent=True)

@bpy.app.handlers.persistent
def _leave_startup(_unused):
    if _client is not None and getattr(_client, 'restart_deadline', None) is not None:
        _client.restart_deadline = 0


def poll():
    if _client is None:return None
    if getattr(_client, 'restart_deadline', None) and bpy.data.is_dirty:
        _leave_startup(None)
    if _offer_auto_updates():return 2.0
    diagnostic_before=_diagnostics.message
    _diagnostics.poll(online=bool(getattr(bpy.app,'online_access',False)))
    if _reporter is not None and not bpy.app.background and not _error_prompt_open and not _diagnostics.busy and bool(getattr(bpy.app,'online_access',False)):
        import queue
        try:payload=_reporter.queue.get_nowait()
        except queue.Empty:payload=None
        if payload:
            shown=False
            manager=bpy.context.window_manager
            if manager is not None and not manager.is_interface_locked:
                for window in manager.windows:
                    if getattr(window,'modal_operators',()):continue
                    for area in window.screen.areas:
                        if area.type!='VIEW_3D':continue
                        region=next((r for r in area.regions if r.type=='WINDOW'),None)
                        if region is None:continue
                        try:
                            with bpy.context.temp_override(window=window,area=area,region=region):
                                result=getattr(bpy.ops,'furby_'+_client.product).error_report_prompt('INVOKE_DEFAULT',payload_json=json.dumps(payload))
                            shown='RUNNING_MODAL' in result
                        except (AttributeError,RuntimeError):pass
                        if shown:break
                    if shown:break
            if not shown:_reporter.queue.put(payload)
    before=_client.message
    _client.poll()
    from . import update_install
    update_install.advance(_client, __package__)
    if _client.product == 'bbe':
        _check_release_choice()
    elif not bpy.app.background and bool(getattr(bpy.app,'online_access',False)):
        _client.maybe_check()
    if _client.busy or before!=_client.message or diagnostic_before!=_diagnostics.message:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()
    return .5 if _client.busy or _diagnostics.busy else 2.0

def unregister():
    global _client, _reporter, _restore_errors, _diagnostics, _error_prompt_open
    if _leave_startup in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_leave_startup)
    if _diagnostics:_diagnostics.close();_diagnostics=None
    _error_prompt_open=False
    from . import update_install
    update_install.cancel_pending()
    if _restore_errors:_restore_errors();_restore_errors=None
    _reporter=None
    if _client is not None:_client.close();_client=None
    if bpy.app.timers.is_registered(poll):bpy.app.timers.unregister(poll)
    for cls in reversed(_classes):bpy.utils.unregister_class(cls)
    _classes.clear()
