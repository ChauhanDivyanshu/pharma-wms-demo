import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../services/api";
import type { AuthUser, View } from "../../types/navigation";
import { errorMessage } from "../../utils/errorMessage";
import "../../styles/admin.css";

type Props = { view: View; user: AuthUser };
type Role = {
  id: number;
  code: string;
  name: string;
  display_name: string;
  description: string;
  is_system_role: boolean;
  is_active: boolean;
  permission_count: number;
  permission_codes: string[];
  assigned_user_count: number;
  navigation: Record<string, boolean>;
};
type UserRow = {
  id: number;
  username: string;
  full_name: string;
  display_name: string;
  email: string;
  phone: string;
  roles: {id:number; code:string; name:string}[];
  is_active: boolean;
  must_change_password: boolean;
  created_at: string;
  last_login_at: string | null;
};
type Permission = {code:string; module:string; action:string; display_name:string; description:string};
type NavigationItem = {key:string; label:string; group:string; permission:string};
type UserPage = {items:UserRow[]; total:number; active_count:number; inactive_count:number};
type RolePage = {items:Role[]; total:number};
type PermissionCatalogue = {permissions:Permission[]; navigation:NavigationItem[]};
type Activity = {id:number; timestamp:string; actor:string; action:string; module:string; entity_type:string; entity_id:string; description:string; outcome:string; source:string; correlation_id:string; remote_address:string};
type ActivityPage = {items:Activity[]; total:number; page:number; page_size:number};

const dateText = (value: string | null) => value
  ? new Date(value).toLocaleString("en-IN", {timeZone:"Asia/Kolkata"})
  : "Never";
const checked = <T,>(values: T[], value: T) => values.includes(value)
  ? values.filter(item => item !== value)
  : [...values, value];
const nonEmptyParams = (values: Record<string, string | number | undefined>) =>
  Object.fromEntries(Object.entries(values).filter(([, value]) => value !== undefined && String(value).trim() !== ""));

function RoleMultiSelect({options, selectedIds, onChange, disabled, required}: {
  options: Role[];
  selectedIds: number[];
  onChange: (ids: number[]) => void;
  disabled: boolean;
  required: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, []);
  const selected = options.filter(role => selectedIds.includes(role.id));
  const matches = options.filter(role => `${role.display_name} ${role.code}`.toLowerCase().includes(search.toLowerCase()));
  return <div className="role-picker" ref={root}>
    <button className="role-picker-trigger" type="button" disabled={disabled} aria-label={`Assigned roles, ${selected.length} selected`} aria-expanded={open} onClick={() => setOpen(!open)}>
      {selected.length ? `${selected.length} role${selected.length === 1 ? "" : "s"} selected` : "Select roles"}
      <span aria-hidden="true">{open ? "−" : "+"}</span>
    </button>
    {selected.length > 0 && <div className="role-picker-chips">
      {selected.map(role => <span className="role-chip" key={role.id}>{role.display_name}
        <button type="button" aria-label={`Remove ${role.display_name}`} disabled={disabled || (required && selected.length === 1)} onClick={() => onChange(selectedIds.filter(id => id !== role.id))}>×</button>
      </span>)}
    </div>}
    {open && <div className="role-picker-menu">
      <input autoFocus aria-label="Search roles" placeholder="Search roles…" value={search} onChange={event => setSearch(event.target.value)}/>
      <div className="role-picker-options">
        {matches.map(role => <label key={role.id}>
          <input type="checkbox" checked={selectedIds.includes(role.id)} onChange={() => onChange(checked(selectedIds, role.id))}/>
          <span>{role.display_name}{role.is_system_role && <small>Protected system role</small>}</span>
        </label>)}
        {!matches.length && <span className="role-picker-empty">No roles match.</span>}
      </div>
    </div>}
  </div>;
}

function GroupCheckbox({values, selected, disabled, onToggle, label}: {
  values: string[];
  selected: string[];
  disabled: boolean;
  onToggle: () => void;
  label: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const count = values.filter(code => selected.includes(code)).length;
  useEffect(() => {
    if (input.current) input.current.indeterminate = count > 0 && count < values.length;
  }, [count, values.length]);
  return <input ref={input} aria-label={label} type="checkbox" checked={values.length > 0 && count === values.length} disabled={disabled || values.length === 0} onChange={onToggle}/>;
}

export function Administration({view, user}: Props) {
  if (view === "adminUsers") return <UsersPage user={user}/>;
  if (view === "adminRoles") return <RolesPage user={user}/>;
  if (view === "adminActivity") return <ActivityPage/>;
  if (view === "adminSystem") return <SystemPage/>;
  return <DatabasePage/>;
}

function PageTitle({eyebrow, title, description}: {eyebrow:string; title:string; description:string}) {
  return <div className="page-title"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{description}</p></div></div>;
}

function ErrorNotice({error}: {error:unknown}) {
  return error ? <div className="notice error" role="alert">{errorMessage(error)}</div> : null;
}

function UsersPage({user}: {user:AuthUser}) {
  const client = useQueryClient();
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const [resetPassword, setResetPassword] = useState("");
  const [form, setForm] = useState({
    full_name:"", username:"", email:"", phone:"", password:"", role_ids:[] as number[],
    is_active:true, must_change_password:true,
  });
  const canCreate = user.permissions.includes("users.create");
  const canUpdate = user.permissions.includes("users.update");
  const canAssign = user.permissions.includes("users.assign_roles");
  const canArchive = user.permissions.includes("users.delete");
  const canReset = user.permissions.includes("users.reset_password");
  const users = useQuery({
    queryKey:["admin-users", search],
    queryFn:async() => (await api.get<UserPage>("/admin/users", {params:{search, page_size:100}})).data,
  });
  const roles = useQuery({
    queryKey:["admin-roles"],
    queryFn:async() => (await api.get<RolePage>("/admin/roles", {params:{page_size:100, status:"active"}})).data,
  });
  const save = useMutation({
    mutationFn:async() => {
      if (selectedId === null) {
        return api.post("/admin/users", form);
      }
      const {password: _password, role_ids, ...profile} = form;
      const updated = await api.patch(`/admin/users/${selectedId}`, profile);
      if (canAssign) await api.put(`/admin/users/${selectedId}/roles`, {role_ids});
      return updated;
    },
    onSuccess:async() => {
      setMessage(selectedId === null ? "User account created." : "User account updated.");
      setForm({full_name:"",username:"",email:"",phone:"",password:"",role_ids:[],is_active:true,must_change_password:true});
      setSelectedId(null);
      await client.invalidateQueries({queryKey:["admin-users"]});
      await client.invalidateQueries({queryKey:["admin-roles"]});
    },
    onError:async error => {
      setMessage(errorMessage(error));
      await client.invalidateQueries({queryKey:["admin-users"]});
      await client.invalidateQueries({queryKey:["admin-roles"]});
    },
  });
  const changeStatus = useMutation({
    mutationFn:async({id,active}:{id:number;active:boolean}) => api.post(`/admin/users/${id}/${active?"activate":"deactivate"}`),
    onSuccess:async() => { setMessage("Account status updated."); await client.invalidateQueries({queryKey:["admin-users"]}); },
    onError:error => setMessage(errorMessage(error)),
  });
  const archive = useMutation({
    mutationFn:async(id:number) => api.delete(`/admin/users/${id}`),
    onSuccess:async() => {setMessage("User archived; audit history is retained.");await client.invalidateQueries({queryKey:["admin-users"]});},
    onError:error => setMessage(errorMessage(error)),
  });
  const reset = useMutation({
    mutationFn:async(id:number) => api.post(`/admin/users/${id}/reset-password`, {temporary_password:resetPassword}),
    onSuccess:async() => {setMessage("Temporary password set; all existing sessions were revoked.");setResetPassword("");setSelectedId(null);await client.invalidateQueries({queryKey:["admin-users"]});},
    onError:error => setMessage(errorMessage(error)),
  });
  const selectUser = (entry:UserRow) => {
    setSelectedId(entry.id);
    setForm({
      full_name:entry.full_name, username:entry.username, email:entry.email, phone:entry.phone,
      password:"", role_ids:entry.roles.map(role=>role.id), is_active:entry.is_active,
      must_change_password:entry.must_change_password,
    });
    setMessage("");
  };
  const submit = (event:FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setMessage("");
    if (selectedId === null && form.role_ids.length === 0) {
      setMessage("Select at least one role before creating the account.");
      return;
    }
    save.mutate();
  };
  return <div className="content admin-page">
    <PageTitle eyebrow="ACCESS ADMINISTRATION" title="Users" description="Create company accounts, assign bounded roles, and revoke access without deleting audit history."/>
    <div className="metric-grid admin-metrics">
      <div className="card metric"><div className="metric-label">Total users</div><div className="metric-value">{users.data?.total ?? "—"}</div></div>
      <div className="card metric"><div className="metric-label">Active</div><div className="metric-value">{users.data?.active_count ?? "—"}</div></div>
      <div className="card metric"><div className="metric-label">Inactive</div><div className="metric-value">{users.data?.inactive_count ?? "—"}</div></div>
    </div>
    <div className="admin-grid users-admin-grid">
      <section className="card pad">
        <div className="section-title"><span className="step">1</span><div><h2>{selectedId === null ? "Create user" : `Edit ${form.username}`}</h2><p>Passwords are hashed and never returned to the browser.</p></div></div>
        <form onSubmit={submit}>
          <div className="field-grid">
            <label>Full name<input required value={form.full_name} onChange={event=>setForm({...form,full_name:event.target.value})}/></label>
            <label>Username<input required minLength={3} disabled={selectedId !== null} value={form.username} onChange={event=>setForm({...form,username:event.target.value})}/></label>
            <label>Email<input type="email" value={form.email} onChange={event=>setForm({...form,email:event.target.value})}/></label>
            <label>Phone<input value={form.phone} onChange={event=>setForm({...form,phone:event.target.value})}/></label>
            {selectedId === null && <label className="span">Initial password<input type="password" minLength={12} required value={form.password} onChange={event=>setForm({...form,password:event.target.value})}/></label>}
            <div className="role-picker-field">
              <span>Assigned roles</span>
              <RoleMultiSelect options={roles.data?.items ?? []} selectedIds={form.role_ids} onChange={role_ids=>setForm({...form,role_ids})} disabled={!canAssign} required={selectedId===null}/>
            </div>
          </div>
          {selectedId === null && <label className="admin-check"><input type="checkbox" checked={form.must_change_password} onChange={event=>setForm({...form,must_change_password:event.target.checked})}/> Require password change at next sign-in</label>}
          {selectedId !== null && <label className="admin-check"><input type="checkbox" checked={form.is_active} onChange={event=>setForm({...form,is_active:event.target.checked})}/> Account is active</label>}
          <div className="form-actions">
            <button className="button primary" disabled={save.isPending || (selectedId===null?(!canCreate||!canAssign):!canUpdate)}>{save.isPending?"Saving…":selectedId===null?"Create account":"Save profile"}</button>
            {selectedId !== null && <button className="button light" type="button" onClick={()=>{setSelectedId(null);setForm({full_name:"",username:"",email:"",phone:"",password:"",role_ids:[],is_active:true,must_change_password:true});}}>Cancel</button>}
          </div>
        </form>
        {!canAssign && <div className="notice">You cannot assign roles; role assignment controls are read-only for your account.</div>}
        {message && <div className="notice" role="status">{message}</div>}
        <ErrorNotice error={users.error || roles.error}/>
        {selectedId !== null && canReset && <div className="admin-inline-reset">
          <div className="section-title"><span className="step">!</span><div><h2>Reset password</h2><p>Issues a temporary password and revokes existing sessions.</p></div></div>
          <label className="block-label">Temporary password<input type="password" minLength={12} value={resetPassword} onChange={event=>setResetPassword(event.target.value)}/></label>
          <button className="button secondary" disabled={reset.isPending || resetPassword.length<12} onClick={()=>reset.mutate(selectedId)}>Reset password</button>
          <ErrorNotice error={reset.error}/>
        </div>}
      </section>
      <section className="card table-card admin-table-card user-directory">
        <div className="admin-table-toolbar"><div><h2>User register</h2><small>Search by name, username or email</small></div><input aria-label="Search users" placeholder="Search users…" value={search} onChange={event=>setSearch(event.target.value)}/></div>
        <div className="table-scroll"><table><thead><tr><th>User</th><th>Roles</th><th>Status</th><th>Last sign-in</th><th>Actions</th></tr></thead><tbody>
        {users.data?.items.map(entry=><tr key={entry.id}>
          <td><strong>{entry.full_name}</strong><small>{entry.username} · {entry.email || "No email"}</small></td>
          <td>{entry.roles.map(role=>role.name).join(", ")}</td>
          <td><span className={entry.is_active?"pill":"admin-status inactive"}>{entry.is_active?"ACTIVE":"INACTIVE"}</span>{entry.must_change_password&&<small>Must change password</small>}</td>
          <td>{dateText(entry.last_login_at)}</td>
          <td><div className="admin-actions">
            <button className="button light" onClick={()=>selectUser(entry)} disabled={!canUpdate}>Edit</button>
            <button className="button light" onClick={()=>changeStatus.mutate({id:entry.id,active:!entry.is_active})} disabled={!canUpdate || entry.id===user.id}>{entry.is_active?"Deactivate":"Activate"}</button>
            <button className="button light" onClick={()=>{if(window.confirm(`Archive ${entry.username}? History is preserved.`))archive.mutate(entry.id);}} disabled={!canArchive || entry.id===user.id}>Archive</button>
          </div></td>
        </tr>)}
        {!users.isLoading && !users.isError && !users.data?.items.length && <tr><td colSpan={5} className="empty">No users match this search.</td></tr>}
        {users.isLoading && <tr><td colSpan={5} className="empty">Loading users…</td></tr>}
        </tbody></table></div>
        <ErrorNotice error={users.error || archive.error || changeStatus.error}/>
      </section>
    </div>
  </div>;
}

function RolesPage({user}: {user:AuthUser}) {
  const client = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [message,setMessage] = useState("");
  const [draft,setDraft] = useState({code:"",display_name:"",description:""});
  const [permissionCodes,setPermissionCodes] = useState<string[]>([]);
  const canCreate=user.permissions.includes("roles.create");
  const canUpdate=user.permissions.includes("roles.update");
  const canGrant=user.permissions.includes("roles.assign_permissions");
  const canDelete=user.permissions.includes("roles.delete");
  const roles=useQuery({queryKey:["admin-roles"],queryFn:async()=>(await api.get<RolePage>("/admin/roles",{params:{page_size:100}})).data});
  const catalogue=useQuery({queryKey:["admin-permissions"],queryFn:async()=>(await api.get<PermissionCatalogue>("/admin/permissions")).data});
  const currentRole=roles.data?.items.find(role=>role.id===selectedId) ?? null;
  const create=useMutation({
    mutationFn:async()=>api.post("/admin/roles",{...draft,permission_codes:permissionCodes,visible_modules:[]}),
    onSuccess:async response=>{setMessage("Role created.");setSelectedId(response.data.id);await client.invalidateQueries({queryKey:["admin-roles"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const savePermissions=useMutation({
    mutationFn:async()=>{
      if(selectedId===null) throw new Error("Select a role first.");
      await api.put(`/admin/roles/${selectedId}/permissions`,{permission_codes:permissionCodes});
      return selectedId;
    },
    onSuccess:async()=>{setMessage("Permission and navigation changes saved; affected sessions were revoked.");await client.invalidateQueries({queryKey:["admin-roles"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const update=useMutation({
    mutationFn:async()=>api.patch(`/admin/roles/${selectedId}`,draft),
    onSuccess:async()=>{setMessage("Role details saved.");await client.invalidateQueries({queryKey:["admin-roles"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const deleteRole=useMutation({
    mutationFn:async()=>api.delete(`/admin/roles/${selectedId}`),
    onSuccess:async()=>{setMessage("Unused custom role deleted.");setSelectedId(null);await client.invalidateQueries({queryKey:["admin-roles"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const selectRole=(role:Role)=>{
    setSelectedId(role.id);
    setDraft({code:role.code,display_name:role.display_name,description:role.description});
    setPermissionCodes(role.permission_codes);
    setMessage("");
  };
  const permissionGroups=useMemo(()=>{
    const groups=new Map<string,Permission[]>();
    for(const permission of catalogue.data?.permissions ?? []) groups.set(permission.module,[...(groups.get(permission.module)??[]),permission]);
    return [...groups.entries()].map(([module,items])=>[module,items.sort((a,b)=>a.action.localeCompare(b.action)||a.display_name.localeCompare(b.display_name))] as const);
  },[catalogue.data]);
  const actionColumns=["read","create","update","delete","approve"] as const;
  const assignableCodes=(catalogue.data?.permissions??[])
    .filter(permission=>user.permissions.includes(permission.code))
    .map(permission=>permission.code);
  const moduleHasPermission=(key:string)=>{
    if(key==="reports")return ["inventory.read","grn.read","sales.read","storage.read","variances.read","rfid.read","printer.read"].some(code=>permissionCodes.includes(code));
    const permission=catalogue.data?.navigation.find(item=>item.key===key)?.permission;
    return Boolean(permission&&permissionCodes.includes(permission));
  };
  const toggleCodes=(codes:string[])=>{
    const changeable=codes.filter(code=>assignableCodes.includes(code));
    const allSelected=changeable.length>0&&changeable.every(code=>permissionCodes.includes(code));
    setPermissionCodes(allSelected
      ? permissionCodes.filter(code=>!changeable.includes(code))
      : [...new Set([...permissionCodes,...changeable])]);
  };
  const actionCodes=(permissions:Permission[],action:string)=>permissions
    .filter(permission=>action==="other"
      ? !actionColumns.includes(permission.action as typeof actionColumns[number])
      : permission.action===action)
    .map(permission=>permission.code);
  return <div className="content admin-page">
    <PageTitle eyebrow="ACCESS ADMINISTRATION" title="Roles & permissions" description="Grant only the permissions an administrator is authorized to delegate. Protected system roles cannot be deleted."/>
    <div className="admin-grid roles-grid">
      <section className="card pad">
        <div className="admin-section-heading"><div className="section-title"><span className="step">1</span><div><h2>{selectedId===null?"Create custom role":"Edit role"}</h2><p>{currentRole?.assigned_user_count??0} assigned users</p></div></div>
          <button type="button" className="button light" disabled={!canCreate} onClick={()=>{setSelectedId(null);setDraft({code:"",display_name:"",description:""});setPermissionCodes([]);setMessage("");}}>New role</button>
        </div>
        <form onSubmit={event=>{event.preventDefault();selectedId===null?create.mutate():update.mutate();}}>
          <div className="field-grid">
            <label>Role code<input required minLength={3} pattern="[a-z][a-z0-9_]*" disabled={selectedId!==null} value={draft.code} onChange={event=>setDraft({...draft,code:event.target.value})}/></label>
            <label>Display name<input required value={draft.display_name} onChange={event=>setDraft({...draft,display_name:event.target.value})}/></label>
            <label className="span">Description<input value={draft.description} onChange={event=>setDraft({...draft,description:event.target.value})}/></label>
          </div>
          <div className="form-actions">
            <button className="button primary" disabled={selectedId===null?!canCreate:!canUpdate}>{selectedId===null?"Create role":"Save details"}</button>
            {selectedId!==null&&!currentRole?.is_system_role&&canDelete&&<button className="button light" type="button" onClick={()=>{if(window.confirm("Delete this role? It must have no assigned users."))deleteRole.mutate();}}>Delete role</button>}
          </div>
        </form>
        {message&&<div className="notice" role="status">{message}</div>}
        <ErrorNotice error={roles.error||catalogue.error||create.error||update.error||deleteRole.error}/>
        <div className="admin-role-list">{roles.data?.items.map(role=><button type="button" className={`admin-role-item${selectedId===role.id?" selected":""}`} key={role.id} onClick={()=>selectRole(role)}>
          <span><strong>{role.display_name}</strong><small>{role.code}{role.is_system_role?" · Protected":""}</small></span><span>{role.assigned_user_count} users · {role.permission_count} permissions</span>
        </button>)}</div>
      </section>
      <section className="card pad">
        <div className="section-title"><span className="step">2</span><div><h2>Permission matrix</h2><p>System administrator permissions remain protected.</p></div></div>
        {!currentRole&&<div className="notice">Create or select a role to edit permissions.</div>}
        {currentRole?.is_system_role&&<div className="notice">System role grants are protected and cannot be reduced from this screen.</div>}
        <div className="permission-matrix-toolbar">
          <strong>{permissionCodes.length} selected / {(catalogue.data?.permissions??[]).length} permissions</strong>
          <label><GroupCheckbox values={assignableCodes} selected={permissionCodes} disabled={!currentRole||currentRole.is_system_role||!canGrant} onToggle={()=>toggleCodes(assignableCodes)} label="Select all assignable permissions"/> Select all assignable</label>
        </div>
        <div className="permission-matrix-scroll">
          <table className="permission-matrix">
            <thead><tr><th>Module</th>{actionColumns.map(action=><th key={action}>{action}</th>)}<th>Other</th><th>All</th></tr></thead>
            <tbody>{permissionGroups.map(([module,items])=>{
              const allCodes=items.map(permission=>permission.code);
              const disabled=!currentRole||currentRole.is_system_role||!canGrant;
              return <tr key={module}>
                <th scope="row">{module.replaceAll("_"," ")}</th>
                {[...actionColumns,"other"].map(action=>{
                  const codes=actionCodes(items,action);
                  if(!codes.length)return <td key={action} className="permission-none">—</td>;
                  const checkbox=<GroupCheckbox values={codes} selected={permissionCodes} disabled={disabled} onToggle={()=>toggleCodes(codes)} label={`Select ${action} permissions for ${module}`}/>;
                  if(action==="other")return <td key={action}><details className="permission-details"><summary>{checkbox}<span>{codes.filter(code=>permissionCodes.includes(code)).length}/{codes.length}</span></summary><div>{items.filter(permission=>codes.includes(permission.code)).map(permission=><label key={permission.code} title={permission.description}><input type="checkbox" checked={permissionCodes.includes(permission.code)} disabled={disabled||!user.permissions.includes(permission.code)} onChange={()=>setPermissionCodes(checked(permissionCodes,permission.code))}/>{permission.display_name}</label>)}</div></details></td>;
                  return <td key={action} title={items.filter(permission=>codes.includes(permission.code)).map(permission=>permission.display_name).join(", ")}>{checkbox}{codes.length>1&&<small>{codes.filter(code=>permissionCodes.includes(code)).length}/{codes.length}</small>}</td>;
                })}
                <td><GroupCheckbox values={allCodes} selected={permissionCodes} disabled={disabled} onToggle={()=>toggleCodes(allCodes)} label={`Select all permissions for ${module}`}/></td>
              </tr>;
            })}</tbody>
            <tfoot><tr><th>All modules</th>{[...actionColumns,"other"].map(action=>{
              const codes=(catalogue.data?.permissions??[]).filter(permission=>action==="other"
                ? !actionColumns.includes(permission.action as typeof actionColumns[number])
                : permission.action===action).map(permission=>permission.code);
              return <td key={action}><GroupCheckbox values={codes} selected={permissionCodes} disabled={!currentRole||currentRole.is_system_role||!canGrant} onToggle={()=>toggleCodes(codes)} label={`Select all ${action} permissions`}/></td>;
            })}<td><GroupCheckbox values={assignableCodes} selected={permissionCodes} disabled={!currentRole||currentRole.is_system_role||!canGrant} onToggle={()=>toggleCodes(assignableCodes)} label="Select all assignable permissions"/></td></tr></tfoot>
          </table>
        </div>
        <div className="permission-key"><span>READ</span><span>CREATE</span><span>UPDATE</span><span>DELETE</span><span>APPROVE</span><span>OTHER actions are available from the cell menu</span></div>
        <div className="permission-module">
          <h3>Available modules</h3>
          <p>Modules appear automatically when this role has their required permission. Page access is checked again by the app and API.</p>
          {(catalogue.data?.navigation??[]).map(item=><label className="admin-check permission-row" key={item.key}>
            <input type="checkbox" checked={moduleHasPermission(item.key)} disabled/>
            <span>{item.label}<small>{item.group} · {item.permission}</small></span>
          </label>)}
        </div>
        {currentRole&&<button className="button primary" disabled={!canGrant||currentRole.is_system_role||savePermissions.isPending} onClick={()=>savePermissions.mutate()}>{savePermissions.isPending?"Saving…":"Save permissions & navigation"}</button>}
        {!canGrant&&<div className="notice">You have read-only access to this matrix.</div>}
      </section>
    </div>
  </div>;
}

function ActivityPage() {
  const [filters,setFilters]=useState({actor:"",module:"",action:"",outcome:"",source:"",from_date:"",to_date:"",search:""});
  const [submitted,setSubmitted]=useState(filters);
  const invalidDateRange=Boolean(filters.from_date&&filters.to_date&&filters.from_date>filters.to_date);
  const queryParams=nonEmptyParams({...submitted,page:1,page_size:100});
  const query=useQuery({
    queryKey:["admin-activity",submitted],
    queryFn:async()=>(await api.get<ActivityPage>("/admin/activity-logs",{params:queryParams})).data,
  });
  const exportCsv=useMutation({
    mutationFn:async()=> (await api.get<Blob>("/admin/activity-logs/export",{params:nonEmptyParams(submitted),responseType:"blob"})).data,
    onSuccess:blob=>{const url=URL.createObjectURL(blob);const anchor=document.createElement("a");anchor.href=url;anchor.download="wms-activity-logs.csv";anchor.click();URL.revokeObjectURL(url);},
  });
  return <div className="content admin-page">
    <PageTitle eyebrow="SECURITY & ACCOUNTABILITY" title="Activity logs" description="Review actor, operation, outcome and correlation details for authorized administrative and warehouse actions."/>
    <form className="card admin-filter-bar" onSubmit={event=>{event.preventDefault();if(!invalidDateRange)setSubmitted(filters);}}>
      <label>Actor<input value={filters.actor} onChange={event=>setFilters({...filters,actor:event.target.value})}/></label>
      <label>Module<input value={filters.module} onChange={event=>setFilters({...filters,module:event.target.value})}/></label>
      <label>Action<input value={filters.action} onChange={event=>setFilters({...filters,action:event.target.value})}/></label>
      <label>Outcome<select value={filters.outcome} onChange={event=>setFilters({...filters,outcome:event.target.value})}><option value="">All</option><option>SUCCESS</option><option>FAILED</option><option>DENIED</option><option>UNKNOWN</option></select></label>
      <label>Source<select value={filters.source} onChange={event=>setFilters({...filters,source:event.target.value})}><option value="">All</option><option>APP</option><option>API</option><option>SYSTEM</option><option>DEVICE</option></select></label>
      <label>From<input type="date" value={filters.from_date} onChange={event=>setFilters({...filters,from_date:event.target.value})}/></label>
      <label>To<input type="date" value={filters.to_date} onChange={event=>setFilters({...filters,to_date:event.target.value})}/></label>
      <label className="admin-search">Search<input value={filters.search} onChange={event=>setFilters({...filters,search:event.target.value})}/></label>
      <button className="button primary" disabled={invalidDateRange}>Apply filters</button>
      <button className="button secondary" type="button" disabled={exportCsv.isPending||invalidDateRange||query.isError} onClick={()=>exportCsv.mutate()}>{exportCsv.isPending?"Preparing…":"Export CSV"}</button>
      <button className="button light" type="button" onClick={()=>{const cleared={actor:"",module:"",action:"",outcome:"",source:"",from_date:"",to_date:"",search:""};setFilters(cleared);setSubmitted(cleared);}}>Clear filters</button>
    </form>
    {invalidDateRange&&<div className="notice error" role="alert">The start date must be on or before the end date.</div>}
    <ErrorNotice error={exportCsv.error}/>
    <section className="card table-card admin-table-card">
      <div className="admin-table-toolbar"><div><h2>Audit events</h2><small>{query.data?.total??0} matching records</small></div></div>
      <div className="table-scroll"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Resource</th><th>Result</th><th>Source / correlation</th></tr></thead><tbody>
        {query.data?.items.map(entry=><tr key={entry.id}>
          <td>{dateText(entry.timestamp)}</td><td>{entry.actor}<small>{entry.remote_address}</small></td>
          <td><strong>{entry.action}</strong><small>{entry.description}</small></td>
          <td>{entry.entity_type} · {entry.entity_id}</td>
          <td><span className={entry.outcome==="SUCCESS"?"pill":"admin-status inactive"}>{entry.outcome}</span></td>
          <td>{entry.source}<small className="mono">{entry.correlation_id}</small></td>
        </tr>)}
        {query.isLoading&&<tr><td colSpan={6} className="empty">Loading activity records…</td></tr>}
        {!query.isLoading&&!query.isError&&!query.data?.items.length&&<tr><td colSpan={6} className="empty">No audit events match the current filters.</td></tr>}
      </tbody></table></div>
      <ErrorNotice error={query.error}/>
    </section>
  </div>;
}

function SystemPage() {
  const query=useQuery({
    queryKey:["admin-system-status"],
    queryFn:async()=>(await api.get<Record<string,string>>("/admin/system/status")).data,
    refetchInterval:30_000,
  });
  return <div className="content admin-page">
    <PageTitle eyebrow="SYSTEM" title="System monitoring" description="Read-only service health and configuration metadata. Secrets and environment values are never displayed."/>
    <section className="card pad admin-status-grid">
      {Object.entries(query.data??{}).map(([key,value])=><div key={key}><small>{key.replaceAll("_"," ")}</small><strong>{value}</strong></div>)}
      {!query.data&&!query.isLoading&&<ErrorNotice error={query.error}/>}
      {query.isLoading&&<div className="empty">Checking application services…</div>}
    </section>
    <div className="notice">Health status is rechecked every 30 seconds. Detailed host metrics are not exposed by this local demo.</div>
  </div>;
}

function DatabasePage() {
  const client=useQueryClient();
  const [mode,setMode]=useState<"warehouse"|"factory">("warehouse");
  const [notice,setNotice]=useState("");
  const status=useQuery({queryKey:["admin-database-status"],queryFn:async()=>(await api.get<Record<string,unknown>>("/admin/database/status")).data});
  const backups=useQuery({queryKey:["admin-database-backups"],queryFn:async()=>(await api.get<{items:{filename:string;created_at:string;created_by:string;checksum_sha256:string;integrity_result:string}[]}>("/admin/database/backups")).data});
  const createBackup=useMutation({
    mutationFn:async()=>(await api.post<{filename:string;checksum_sha256:string;integrity_result:string}>("/admin/database/backup")).data,
    onSuccess:async data=>{setNotice(`Verified backup created: ${data.filename}`);await client.invalidateQueries({queryKey:["admin-database-backups"]});},
    onError:error=>setNotice(errorMessage(error)),
  });
  const preview=useMutation({
    mutationFn:async()=>(await api.post<Record<string,unknown>>(`/admin/database/reset/preview?mode=${mode}`)).data,
    onSuccess:data=>setNotice(JSON.stringify(data,null,2)),
    onError:error=>setNotice(errorMessage(error)),
  });
  const download=useMutation({
    mutationFn:async(filename:string)=>({filename,blob:(await api.get<Blob>(`/admin/database/backups/${encodeURIComponent(filename)}/download`,{responseType:"blob"})).data}),
    onSuccess:({filename,blob})=>{const url=URL.createObjectURL(blob);const anchor=document.createElement("a");anchor.href=url;anchor.download=filename;anchor.click();URL.revokeObjectURL(url);},
    onError:error=>setNotice(errorMessage(error)),
  });
  const counts=status.data?.counts as Record<string,number>|undefined;
  return <div className="content admin-page">
    <PageTitle eyebrow="DATA PROTECTION" title="Database management" description="Create verified SQLite backups and preview reset scope. Destructive reset is only available through the protected offline CLI."/>
    <section className="card pad">
      <div className="section-title"><span className="step">1</span><div><h2>Database status</h2><p>Connection details are limited to non-secret identity and schema metadata.</p></div></div>
      <div className="admin-status-grid">{Object.entries(status.data??{}).filter(([key])=>key!=="counts").map(([key,value])=><div key={key}><small>{key.replaceAll("_"," ")}</small><strong>{String(value)}</strong></div>)}</div>
      <div className="metric-grid admin-metrics">{Object.entries(counts??{}).map(([key,value])=><div className="card metric" key={key}><div className="metric-label">{key.replaceAll("_"," ")}</div><div className="metric-value">{value}</div></div>)}</div>
      <ErrorNotice error={status.error}/>
    </section>
    <section className="card pad admin-section">
      <div className="section-title"><span className="step">2</span><div><h2>Verified backups</h2><p>Backup integrity and SHA-256 are verified before the record is saved.</p></div></div>
      <button className="button primary" disabled={createBackup.isPending} onClick={()=>createBackup.mutate()}>{createBackup.isPending?"Creating verified backup…":"Create backup"}</button>
      {notice&&<div className="notice" role="status"><pre>{notice}</pre></div>}
      <div className="table-scroll admin-backups"><table><thead><tr><th>Created</th><th>Filename</th><th>Created by</th><th>Integrity</th><th>SHA-256</th><th>Action</th></tr></thead><tbody>
        {backups.data?.items.map(item=><tr key={item.filename}><td>{dateText(item.created_at)}</td><td>{item.filename}</td><td>{item.created_by}</td><td>{item.integrity_result}</td><td className="mono">{item.checksum_sha256}</td><td><button className="button light" disabled={download.isPending} onClick={()=>download.mutate(item.filename)}>Download</button></td></tr>)}
        {!backups.isLoading&&!backups.data?.items.length&&<tr><td colSpan={6} className="empty">No verified backups are recorded.</td></tr>}
      </tbody></table></div>
      <ErrorNotice error={backups.error}/>
    </section>
    <section className="card pad admin-section">
      <div className="section-title"><span className="step">3</span><div><h2>Reset preview</h2><p>Preview only—no data is deleted from this screen.</p></div></div>
      <div className="admin-reset-controls">
        <label className="block-label">Reset scope<select value={mode} onChange={event=>setMode(event.target.value as "warehouse"|"factory")}><option value="warehouse">Warehouse transactions and stock</option><option value="factory">Factory reset (retain this Super Admin)</option></select></label>
        <button className="button secondary" disabled={preview.isPending} onClick={()=>preview.mutate()}>{preview.isPending?"Preparing preview…":"Preview reset scope"}</button>
      </div>
      {preview.data&&<pre className="admin-preview">{JSON.stringify(preview.data,null,2)}</pre>}
      <div className="notice error">Never run a reset while the WMS is open. The offline tool requires the Super Admin password, an exact confirmation phrase and a verified pre-reset backup. Printer profiles and vendor files are kept outside the database.</div>
      <code className="admin-cli">python backend\scripts\reset_database.py --mode {mode} --confirm "{mode==="warehouse"?"RESET WAREHOUSE DATA":"FACTORY RESET"}"</code>
      <ErrorNotice error={preview.error}/>
    </section>
  </div>;
}
