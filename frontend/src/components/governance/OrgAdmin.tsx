import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Building2, Plus, Trash2 } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { DataTable, EmptyState, ErrorState, FormField, LoadingState, PageShell, SectionCard, toast } from '../shared';
import { friendlyError, govApi, withConfirm, type DeptItem, type MemberItem, type OrgResp } from '../../api';

const SCOPE_LABELS: Record<string, string> = { all: '全店可见', dept: '本部门可见', self: '仅本人可见' };

function DeptTree({ depts, parentId, depth, onDelete }: { depts: DeptItem[]; parentId: number; depth: number; onDelete: (d: DeptItem) => void }) {
  const children = depts.filter((d) => d.parent_id === parentId);
  if (!children.length) return null;
  return (
    <ul className="space-y-1">
      {children.map((d) => (
        <li key={d.id}>
          <div className="flex items-center justify-between rounded-xl border border-border px-4 py-2.5" style={{ marginLeft: depth * 20 }}>
            <span className="flex items-center gap-2 text-sm"><Building2 className="h-4 w-4 text-muted-foreground" /> {d.name} <Badge variant="muted">{d.member_count} 人</Badge></span>
            <Button size="sm" variant="outline" onClick={() => onDelete(d)}><Trash2 className="h-3.5 w-3.5" /> 删除</Button>
          </div>
          <DeptTree depts={depts} parentId={d.id} depth={depth + 1} onDelete={onDelete} />
        </li>
      ))}
    </ul>
  );
}

/** 组织管理（单商家轻量）：部门树/成员归属/角色权限矩阵。 */
export default function OrgAdmin() {
  const [deptName, setDeptName] = useState('');
  const [deptParent, setDeptParent] = useState('0');
  const [roleName, setRoleName] = useState('');
  const [rolePerms, setRolePerms] = useState<string[]>([]);
  const [editingRole, setEditingRole] = useState<number | null>(null);

  // 批 6：拉取改 react-query。
  const queryClient = useQueryClient();
  const orgQuery = useQuery({ queryKey: ['governance', 'org'], queryFn: () => govApi.org() });
  const data: OrgResp | null = orgQuery.data ?? null;
  const loading = orgQuery.isPending;
  const error = orgQuery.error ? friendlyError(orgQuery.error, '组织数据加载失败') : '';

  const load = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['governance', 'org'] }),
    [queryClient],
  );

  const createDept = async () => {
    try {
      await govApi.createDept(deptName.trim(), Number(deptParent));
      toast.success('部门已创建');
      setDeptName('');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '创建部门失败'));
    }
  };

  const deleteDept = async (d: DeptItem) => {
    if (!window.confirm(`删除部门「${d.name}」？成员将变为未分配。`)) return;
    try {
      await govApi.deleteDept(d.id);
      toast.success('部门已删除');
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '删除部门失败'));
    }
  };

  const assign = async (m: MemberItem, body: Record<string, unknown>) => {
    try {
      await govApi.assignMember(m.user_id, body);
      toast.success(`成员 ${m.username} 归属已更新`);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '更新归属失败'));
    }
  };

  const saveRole = async () => {
    try {
      if (editingRole != null) {
        const done = await withConfirm('修改角色权限', (confirm) => govApi.updateRole(editingRole, rolePerms, confirm));
        if (done) toast.success('自定义角色权限已更新');
      } else {
        await govApi.createRole(roleName.trim(), rolePerms);
        toast.success('自定义角色已创建');
      }
      setRoleName('');
      setRolePerms([]);
      setEditingRole(null);
      await load();
    } catch (err) {
      toast.error(friendlyError(err, '保存角色失败'));
    }
  };

  const togglePerm = (key: string, checked: boolean) => {
    setRolePerms((prev) => checked ? [...prev, key] : prev.filter((p) => p !== key));
  };

  if (loading) return <PageShell kicker="ORGANIZATION" title="组织管理" description="" breadcrumb={['CommercePilot', '管理后台', '组织与安全', '组织管理']} workflow=""><LoadingState label="正在加载组织数据…" /></PageShell>;
  if (error || !data) return <PageShell kicker="ORGANIZATION" title="组织管理" description="" breadcrumb={['CommercePilot', '管理后台', '组织与安全', '组织管理']} workflow=""><ErrorState text={error || '加载失败'} onRetry={() => void load()} /></PageShell>;

  const memberColumns = [
    { accessorKey: 'username', header: '成员', cell: ({ row }: { row: { original: MemberItem } }) => <span><span className="block font-medium">{row.original.username}</span><span className="text-xs text-muted-foreground">{row.original.role}</span></span> },
    {
      id: 'dept', header: '部门', size: 180,
      cell: ({ row }: { row: { original: MemberItem } }) => (
        <select aria-label="部门" className="h-8 rounded-md border border-input bg-background px-2 text-xs" value={row.original.dept_id} onChange={(e) => void assign(row.original, { dept_id: Number(e.target.value) })}>
          <option value={0}>未分配</option>
          {data.overview.departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      ),
    },
    {
      id: 'custom_role', header: '自定义角色', size: 180,
      cell: ({ row }: { row: { original: MemberItem } }) => (
        <select aria-label="自定义角色" className="h-8 rounded-md border border-input bg-background px-2 text-xs" value={row.original.custom_role} onChange={(e) => void assign(row.original, { custom_role: e.target.value })}>
          <option value="">无</option>
          {data.matrix.custom_roles.map((r) => <option key={r.id} value={r.name}>{r.name}</option>)}
        </select>
      ),
    },
    {
      id: 'scope', header: '数据可见范围', size: 160,
      cell: ({ row }: { row: { original: MemberItem } }) => (
        <select aria-label="数据可见范围" className="h-8 rounded-md border border-input bg-background px-2 text-xs" value={row.original.data_scope} onChange={(e) => void assign(row.original, { data_scope: e.target.value })}>
          {Object.entries(SCOPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      ),
    },
  ];

  return (
    <PageShell kicker="ORGANIZATION" subtitle="单商家单组织：部门归属、角色权限点与数据可见范围。"
      title="组织管理"
      description="单商家单组织：部门归属、角色权限点与数据可见范围。"
      breadcrumb={['CommercePilot', '管理后台', '组织与安全', '组织管理']}
      workflow="建部门（1 步）→ 分配成员（1 步）→ 按需配自定义角色"
    >
      <Alert variant="info" className="mb-4">
        <Building2 className="h-4 w-4" />
        <AlertTitle>单商家轻量边界</AlertTitle>
        <AlertDescription>{data.overview.boundary}。内置矩阵 owner &gt; admin &gt; operator 后端强制；自定义角色为权限点模板，指派后按权限点放行对应治理端点。</AlertDescription>
      </Alert>
      <div className="grid gap-6 xl:grid-cols-3">
        <SectionCard title={`${data.overview.org_name} · 部门树`} description={`共 ${data.overview.dept_count} 个部门 · 未分配 ${data.overview.unassigned_count} 人`}>
          {data.overview.departments.length ? <DeptTree depts={data.overview.departments} parentId={0} depth={0} onDelete={(d) => void deleteDept(d)} /> : <EmptyState compact title="暂无部门" description="在下方创建第一个部门（如运营部）。" />}
          <div className="mt-4 space-y-3">
            <FormField label="新部门名称"><Input value={deptName} placeholder="如 运营部" onChange={(e) => setDeptName(e.target.value)} /></FormField>
            <FormField label="上级部门">
              <Select value={deptParent} onValueChange={setDeptParent}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="0">顶级部门</SelectItem>
                  {data.overview.departments.map((d) => <SelectItem key={d.id} value={String(d.id)}>{d.name}</SelectItem>)}
                </SelectContent>
              </Select>
            </FormField>
            <Button disabled={!deptName.trim()} onClick={() => void createDept()}><Plus /> 创建部门</Button>
          </div>
        </SectionCard>
        <SectionCard title="成员归属" description="部门/自定义角色/可见范围即时保存并写审计" className="xl:col-span-2">
          <DataTable columns={memberColumns as never} data={data.members.items} getRowId={(row) => String(row.user_id)} pageSize={10} totalLabel="名成员" />
        </SectionCard>
      </div>
      <div className="mt-4 grid gap-6 xl:grid-cols-3">
        <SectionCard title="角色权限矩阵" description="内置角色权限点（owner 全量锁定）" className="xl:col-span-2">
          <div className="space-y-3">
            {data.matrix.builtin_roles.map((r) => (
              <div key={r.name} className="bx-card p-5">
                <div className="flex items-center gap-2"><Badge variant={r.name === 'owner' ? 'danger' : r.name === 'admin' ? 'warning' : 'info'}>{r.name} {r.label}</Badge>{r.locked && <Badge variant="muted">不可削减</Badge>}<span className="text-xs text-muted-foreground">{r.permissions.length} 个权限点</span></div>
                {r.note && <p className="mt-1 text-xs text-muted-foreground">{r.note}</p>}
                <div className="mt-2 flex flex-wrap gap-1">
                  {data.matrix.points.map((p) => <Badge key={p.key} variant={r.permissions.includes(p.key) ? 'success' : 'muted'}>{p.label}</Badge>)}
                </div>
              </div>
            ))}
            {data.matrix.custom_roles.map((r) => (
              <div key={r.id} className="bx-card p-5">
                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-2"><Badge variant="info">{r.name}</Badge><span className="text-xs text-muted-foreground">自定义 · {r.permissions.length} 个权限点</span></span>
                  <span className="flex gap-2">
                    <Button size="sm" variant="outline" onClick={() => { setEditingRole(r.id); setRoleName(r.name); setRolePerms(r.permissions); }}>编辑权限</Button>
                    <Button size="sm" variant="outline" onClick={() => { if (window.confirm(`删除自定义角色「${r.name}」？`)) void govApi.deleteRole(r.id).then(load).catch((e) => toast.error(friendlyError(e, '删除失败'))); }}>删除</Button>
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1">{r.permissions.map((p) => <Badge key={p} variant="success">{data.matrix.points.find((x) => x.key === p)?.label ?? p}</Badge>)}</div>
              </div>
            ))}
          </div>
        </SectionCard>
        <SectionCard title={editingRole != null ? '编辑自定义角色权限' : '新建自定义角色'} description="勾选权限点后保存">
          <div className="space-y-3">
            <FormField label="角色名称"><Input value={roleName} disabled={editingRole != null} placeholder="如 审计员" onChange={(e) => setRoleName(e.target.value)} /></FormField>
            <div className="grid max-h-72 gap-2 overflow-y-auto pr-1">
              {data.matrix.points.map((p) => (
                <label key={p.key} className="flex items-center gap-2 text-sm">
                  <Checkbox checked={rolePerms.includes(p.key)} onCheckedChange={(v) => togglePerm(p.key, Boolean(v))} />
                  {p.label}
                </label>
              ))}
            </div>
            <div className="flex gap-2">
              <Button disabled={editingRole == null && !roleName.trim()} onClick={() => void saveRole()}>{editingRole != null ? '保存权限（二次确认）' : '创建角色'}</Button>
              {editingRole != null && <Button variant="outline" onClick={() => { setEditingRole(null); setRoleName(''); setRolePerms([]); }}>取消编辑</Button>}
            </div>
          </div>
        </SectionCard>
      </div>
    </PageShell>
  );
}
