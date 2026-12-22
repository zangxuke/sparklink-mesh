#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT=os.path.abspath(os.path.join(os.path.dirname(__file__),'..'))
APP=os.path.join(ROOT,'app')
sys.path.insert(0,APP)

from slb_common import (parse_get_rssi, parse_scan_output, parse_view_users, normalize_mac,
                        masked_mac_matches, ordered_candidates, non_mesh_ipv4, wired_action, run_logged)
import slb_meshd
from slb_meshd import validate_topology, MeshRuntime

TOPO=os.path.join(ROOT,'config','topology.json')

class ParserTests(unittest.TestCase):
    def test_rssi_table(self):
        x=parse_get_rssi('user_idx rssi rsrp snr\n0 -64 -71 22\n')
        self.assertTrue(x['ok']); self.assertEqual(x['rssi_dbm'],-64); self.assertEqual(x['snr_db'],22)
    def test_rssi_key_value(self):
        x=parse_get_rssi('rssi:-77 rsrp:-90 snr:13')
        self.assertTrue(x['ok']); self.assertEqual(x['rssi_dbm'],-77)
    def test_rssi_unparseable_is_safe(self):
        x=parse_get_rssi('success but no numeric radio metric')
        self.assertFalse(x['ok']); self.assertIsNone(x['rssi_dbm'])
    def test_scan(self):
        rows=parse_scan_output('DOMAIN_NAME:gnode_070, CELL_ID:2, CHANNEL:1875, RSSI:-64')
        self.assertEqual(rows[0]['ssid'],'gnode_070'); self.assertEqual(rows[0]['rssi_dbm'],-64)
    def test_view_users_masked_mac(self):
        x=parse_view_users('vap0 cfg:[SUCC]vap_role[1], vap_state[1], user_num[1]\nuser_idx mac_addr\n4 88:xx:xx:xx:33:00')
        self.assertEqual(x['user_num'],1); self.assertEqual(x['users'][0]['user_idx'],4)
        self.assertEqual(x['users'][0]['mac'],'88:xx:xx:xx:33:00')
    def test_masked_mac_match(self):
        self.assertTrue(masked_mac_matches('88:xx:xx:xx:33:00','88:66:55:44:33:00'))
        self.assertFalse(masked_mac_matches('88:xx:xx:xx:22:00','88:66:55:44:33:00'))


class WiredSafetyTests(unittest.TestCase):
    def test_no_carrier_never_writes_mesh_address(self):
        self.assertEqual(wired_action(False, [], '172.20.32.1/30', 'unavailable', 0), 'wait_carrier')
        self.assertEqual(wired_action(None, [], '172.20.32.1/30', 'unknown', 0), 'wait_carrier')

    def test_management_dhcp_address_is_preserved_then_mesh_is_secondary(self):
        addresses=['10.15.11.149/23']
        self.assertEqual(non_mesh_ipv4(addresses, '172.20.32.1/30'), addresses)
        self.assertEqual(wired_action(True, addresses, '172.20.32.1/30', 'connected', 10), 'add_secondary')

    def test_boot_probe_waits_before_p2p(self):
        self.assertEqual(wired_action(True, [], '172.20.32.1/30', 'connecting', 8), 'wait_management')

    def test_p2p_only_after_probe_expires(self):
        self.assertEqual(wired_action(True, [], '172.20.32.1/30', 'disconnected', 0), 'add_p2p')

    def test_existing_mesh_address_is_idempotent(self):
        self.assertEqual(wired_action(True, ['172.20.32.1/30'], '172.20.32.1/30', 'unmanaged', 0), 'existing')

    def test_dual_address_is_idempotent(self):
        self.assertEqual(wired_action(True, ['10.15.11.149/23','172.20.32.1/30'], '172.20.32.1/30', 'connected', 0), 'existing')

    def test_link_local_is_not_mistaken_for_management(self):
        self.assertEqual(non_mesh_ipv4(['169.254.1.2/16'], '172.20.32.1/30'), [])

class TopologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(TOPO,encoding='utf-8') as h:
            cls.top=json.load(h)
    def test_validate(self):
        validate_topology(self.top)
    def test_all_nodes(self):
        self.assertEqual(set(self.top['nodes']),{'Tt','G1','T1','G2','T2','G3','T3','Tr'})
    def test_unique_sparklink_addresses(self):
        ips=[v['sparklink_ip'] for v in self.top['nodes'].values()]
        macs=[v['sparklink_mac'] for v in self.top['nodes'].values()]
        self.assertEqual(len(ips),len(set(ips))); self.assertEqual(len(macs),len(set(macs)))
    def test_existing_old_roles_preserved(self):
        self.assertEqual(self.top['nodes']['Tt']['profile'],'tnode0')
        self.assertEqual(self.top['nodes']['T1']['profile'],'tnode2')
        self.assertEqual(self.top['nodes']['G1']['profile'],'gnode0')
        self.assertEqual(self.top['nodes']['G2']['profile'],'gnode1')
    def test_new_role_profiles(self):
        self.assertEqual(self.top['nodes']['T2']['profile'],'tnode3')
        self.assertEqual(self.top['nodes']['G3']['profile'],'gnode2')
        self.assertEqual(self.top['nodes']['T3']['profile'],'tnode4')
        self.assertEqual(self.top['nodes']['Tr']['profile'],'tnode5')
    def test_new_board_mac_aliases(self):
        aliases=self.top['hardware_aliases']
        self.assertEqual(aliases['82:fd:96:27:ac:39'],'T2')
        self.assertEqual(aliases['4a:25:54:ee:08:86'],'G3')
        self.assertEqual(aliases['ae:f8:3e:8a:a0:38'],'T3')
        self.assertEqual(aliases['6a:84:11:fc:31:e0'],'Tr')
    def test_role_specific_vendor_loaders_are_selected(self):
        loaders=self.top['global']['radio_loaders']
        self.assertEqual(loaders['tnode'], '/data/load_gt.sh')
        self.assertEqual(loaders['gnode'], '/data/load_gt_gext.sh')
        self.assertNotIn('g_profile_env', self.top)

    def test_gnode_ssids_are_explicit(self):
        self.assertEqual(self.top['nodes']['G1']['ssid'], 'gnode_070')
        self.assertEqual(self.top['nodes']['G2']['ssid'], 'gnode_071')
        self.assertEqual(self.top['nodes']['G3']['ssid'], 'gnode_072')
    def test_ppt_candidate_matrix_is_strict(self):
        self.assertEqual([c['g_id'] for c in self.top['nodes']['Tt']['candidates']], ['G1','G2'])
        self.assertEqual([c['g_id'] for c in self.top['nodes']['T1']['candidates']], ['G3'])
        self.assertEqual([c['g_id'] for c in self.top['nodes']['T2']['candidates']], ['G1'])
        self.assertEqual([c['g_id'] for c in self.top['nodes']['T3']['candidates']], ['G2'])
        self.assertEqual([c['g_id'] for c in self.top['nodes']['Tr']['candidates']], ['G3'])
        self.assertNotIn('G2', [c['g_id'] for c in self.top['nodes']['T1']['candidates']])

    def test_fast_target(self):
        f=self.top['global']['fast_link']
        theoretical=f['poll_interval_sec']*f['rssi_low_consecutive']+f['fast_join_verify_timeout_sec']
        self.assertLessEqual(theoretical,1.0)
    def test_wired_network_safety_policy(self):
        w=self.top['global']['wired_network']
        self.assertTrue(w['networkmanager_safe'])
        self.assertTrue(w['preserve_management_ipv4'])
        self.assertGreaterEqual(w['management_probe_sec'], 12.0)
    def test_video_ports(self):
        self.assertEqual(self.top['nodes']['Tt']['business']['listen']['port'],7001)
        self.assertEqual(self.top['nodes']['Tr']['business']['next']['port'],7000)
        self.assertEqual(self.top['global']['udp']['recommended_video_payload_bytes'],1316)
    def derive_path(self, active, branch='primary'):
        nodes=self.top['nodes']
        spark={cfg['sparklink_ip']:nid for nid,cfg in nodes.items()}
        wired={}
        for nid,cfg in nodes.items():
            w=cfg.get('wired',{})
            if w.get('enabled'):
                wired[w.get('local_cidr','').split('/')[0]]=nid
        path=['Tt']; cur='Tt'
        for _ in range(16):
            if cur=='Tr': return path
            spec=nodes[cur].get('control_next',{})
            mode=spec.get('mode')
            if mode=='branch_guard':
                spec=spec[branch]; mode=spec.get('mode')
            if mode=='active_g': nxt=active[cur]
            elif mode=='fixed_node_sparklink': nxt=spec['node_id']
            elif mode=='fixed': nxt=spark.get(spec.get('ip')) or wired.get(spec.get('ip'))
            else: nxt=None
            self.assertIsNotNone(nxt, (cur,spec))
            self.assertNotIn(nxt,path, ('loop',path,nxt))
            path.append(nxt); cur=nxt
        self.fail('path did not reach Tr: '+str(path))

    def test_config_derives_normal_path(self):
        self.assertEqual(self.derive_path({'Tt':'G1','T1':'G3','T2':'G1','T3':'G2'}, 'primary'), ['Tt','G1','T1','G3','Tr'])

    def test_config_derives_obstruction_path(self):
        self.assertEqual(self.derive_path({'Tt':'G1','T1':'G3','T2':'G1','T3':'G2'}, 'backup'), ['Tt','G1','T2','G2','T3','G3','Tr'])

    def test_config_derives_b1_failed_path(self):
        self.assertEqual(self.derive_path({'Tt':'G2','T1':'G3','T2':'G1','T3':'G2'}, 'backup'), ['Tt','G2','T3','G3','Tr'])

    def test_expected_paths(self):
        exp=self.top['viewer']['expected_paths']
        self.assertEqual(exp['normal'],['Tt','G1','T1','G3','Tr'])
        self.assertEqual(exp['B1_B3_obstructed'],['Tt','G1','T2','G2','T3','G3','Tr'])
        self.assertEqual(exp['B1_failed'],['Tt','G2','T3','G3','Tr'])
        self.assertEqual(self.top['viewer']['ppt_logical_paths']['B1_B3_obstructed'],['Tt','G1','T2','G2','T3','Tr'])



class VendorLauncherRegressionTests(unittest.TestCase):
    def test_logged_launcher_does_not_wait_for_background_child_pipe_eof(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        log=os.path.join(td.name,'launcher.log')
        started=__import__('time').monotonic()
        out=run_logged(['bash','-c','sleep 1 & echo parent-done'],log,timeout=0.4)
        elapsed=__import__('time').monotonic()-started
        self.assertTrue(out['ok'],out)
        self.assertLess(elapsed,0.4,out)
        self.assertIn('parent-done',open(log,encoding='utf-8').read())

    def test_strict_health_overrides_false_launcher_timeout(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('T2\n')
        r=MeshRuntime(TOPO,nid)
        r._radio_first_start_attempt=False
        not_ready={'ready':False,'reason':'interface_missing'}
        ready={'ready':True,'reason':'ready','failures':[]}
        launcher={'ok':False,'timeout':True,'stderr':'command timeout','elapsed_ms':30000}
        with mock.patch.object(r,'radio_health',side_effect=[not_ready,ready]), \
             mock.patch.object(r,'vendor_integrity',return_value={'ok':True,'failures':[]}), \
             mock.patch.object(slb_meshd.os.path,'isfile',return_value=True), \
             mock.patch.object(slb_meshd,'run_logged',return_value=launcher):
            out=r.start_radio()
        self.assertTrue(out['ok'],out)
        self.assertTrue(out.get('launcher_warning'))
        self.assertFalse(r._radio_fault_latched)


    def test_healthy_radio_with_missing_uspd_restarts_userspace_only(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('T2\n')
        r=MeshRuntime(TOPO,nid)
        with mock.patch.object(r,'radio_ready',return_value=True), \
             mock.patch.object(r,'ensure_uspd',return_value=True) as eu, \
             mock.patch.object(r,'start_radio') as sr:
            self.assertTrue(r.ensure_radio())
        eu.assert_called_once_with(); sr.assert_not_called()

    def test_healthy_radio_missing_uspd_never_invokes_vendor_loader(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('T2\n')
        r=MeshRuntime(TOPO,nid)
        with mock.patch.object(r,'radio_ready',return_value=True), \
             mock.patch.object(r,'ensure_uspd',return_value=False), \
             mock.patch.object(r,'start_radio') as sr:
            self.assertFalse(r.ensure_radio())
        sr.assert_not_called(); self.assertIn('uspd',r.last_error)


class RadioRuntimeRegressionTests(unittest.TestCase):
    def make_runtime(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('G3\n')
        return MeshRuntime(TOPO,nid)

    @staticmethod
    def fake_run(private_ok=True, essid='gnode_072'):
        def _run(command, timeout=2.0, cwd=None, env=None):
            if command[:2] == ['iwpriv','vap0'] and len(command) == 2:
                text = 'vap0 Available private ioctls :\n  alg (0101) : set 500 char & get 1680 char\n  cali (0102) : set 500 char & get 1680 char\n  cfg (0109) : set 500 char & get 1680 char' if private_ok else 'vap0      no private ioctls.'
                return {'ok':True,'stdout':text,'stderr':'','elapsed_ms':1}
            if command[:2] == ['iwconfig','vap0']:
                return {'ok':True,'stdout':'vap0 IEEE 802.11 ESSID:"%s"\n Access Point: Not-Associated'%essid,'stderr':'','elapsed_ms':1}
            return {'ok':True,'stdout':'','stderr':'','elapsed_ms':1}
        return _run

    def test_ip_only_is_not_radio_ready_without_private_ioctls(self):
        r=self.make_runtime()
        with mock.patch.object(slb_meshd,'interface_exists',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=['192.168.1.215/24']), \
             mock.patch.object(slb_meshd,'interface_mac',return_value='88:66:55:44:33:00'), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run(private_ok=False)):
            h=r.radio_health()
        self.assertFalse(h['ready'])
        self.assertIn('private_ioctl_unavailable',h['failures'])

    def test_g3_strict_health_requires_ip_mac_private_ioctl_and_ssid(self):
        r=self.make_runtime()
        with mock.patch.object(slb_meshd,'interface_exists',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=['192.168.1.215/24']), \
             mock.patch.object(slb_meshd,'interface_mac',return_value='88:66:55:44:33:00'), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run(private_ok=True)):
            h=r.radio_health()
        self.assertTrue(h['ready'],h)
        self.assertTrue(h['private_ioctl']['cfg'])
        self.assertTrue(h['private_ioctl']['alg'])

    def test_wrong_g_ssid_fails_strict_health(self):
        r=self.make_runtime()
        with mock.patch.object(slb_meshd,'interface_exists',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=['192.168.1.215/24']), \
             mock.patch.object(slb_meshd,'interface_mac',return_value='88:66:55:44:33:00'), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run(private_ok=True,essid='gnode_070')):
            h=r.radio_health()
        self.assertFalse(h['ready'])
        self.assertIn('expected_ssid_mismatch',h['failures'])

    def test_vendor_script_contains_static_g2_g3_and_ioctl_gate(self):
        vendor=os.path.join(ROOT,'vendor','load_gt_gext.sh')
        with open(vendor,encoding='utf-8') as handle:
            text=handle.read()
        self.assertIn('gnode1_cfg=',text)
        self.assertIn('gnode2_cfg=',text)
        self.assertIn('wait_for_private_ioctls',text)
        self.assertIn('create_vap_and_wait',text)


class TNodeAssociationRegressionTests(unittest.TestCase):
    def make_runtime(self,node='T2'):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write(node+'\n')
        return MeshRuntime(TOPO,nid)

    def test_view_users_plus_ssid_overrides_transient_iwconfig_not_associated(self):
        r=self.make_runtime('T1')
        peer={'associated':False,'bssid':None,'essid':'gnode_072','command_ok':True}
        users={'command_ok':True,'user_num':1,'users':[{'user_idx':4,'mac':'88:xx:xx:xx:33:00'}]}
        with mock.patch.object(r,'iw_peer',return_value=peer), mock.patch.object(r,'view_users',return_value=users):
            a=r.update_association()
        self.assertEqual(a['candidate']['g_id'],'G3')
        self.assertEqual(r.active_g_id,'G3')
        self.assertEqual(r.active_bssid,'88:66:55:44:33:00')

    def test_view_users_masked_mac_can_identify_target_even_without_ssid(self):
        r=self.make_runtime('T1')
        candidate=ordered_candidates(r.cfg)[0]
        peer={'associated':False,'bssid':None,'essid':None,'command_ok':True}
        users={'command_ok':True,'user_num':1,'users':[{'user_idx':4,'mac':'88:xx:xx:xx:33:00'}]}
        e=r._candidate_evidence(candidate,peer,users)
        self.assertTrue(e['matched']); self.assertTrue(e['masked_mac_match'])

    def test_masked_user_row_overrides_early_target_ssid(self):
        r=self.make_runtime('T1')
        candidate=ordered_candidates(r.cfg)[0]
        peer={'associated':False,'bssid':None,'essid':'gnode_072','command_ok':True}
        users={'command_ok':True,'user_num':1,'users':[{'user_idx':4,'mac':'88:xx:xx:xx:22:00'}]}
        e=r._candidate_evidence(candidate,peer,users)
        self.assertFalse(e['matched'])
        self.assertTrue(e['ssid_match']); self.assertFalse(e['masked_mac_match'])

    def test_single_candidate_tnode_primes_scan_before_first_join(self):
        r=self.make_runtime('T1')
        calls=[]
        with mock.patch.object(r,'update_association',return_value={'candidate':None}), \
             mock.patch.object(r,'scan_candidates',return_value={'ok':True,'results':[{'g_id':'G3'}]}) as scan, \
             mock.patch.object(r,'direct_join',return_value={'ok':True}) as join:
            self.assertTrue(r.startup_join())
        self.assertEqual(scan.call_count,1)
        args=join.call_args[0]
        self.assertEqual(args[0]['g_id'],'G3')
        self.assertEqual(args[1],3.0)
        self.assertEqual(args[2],10.0)

    def test_startup_join_allows_blocking_vendor_ioctl(self):
        r=self.make_runtime('T1')
        candidate=ordered_candidates(r.cfg)[0]
        seen=[]
        def fake_run(command, timeout=2.0, cwd=None, env=None):
            seen.append((list(command),timeout))
            return {'ok':True,'stdout':'cfg:[SUCC]joined bss gnode_072','stderr':'','elapsed_ms':6175}
        verification={'ok':True,'peer':{},'users':{},'evidence':{'matched':True}}
        with mock.patch.object(slb_meshd,'run',side_effect=fake_run), \
             mock.patch.object(r,'_verify_candidate',return_value=verification):
            out=r.direct_join(candidate,3.0,10.0)
        self.assertTrue(out['ok'])
        self.assertEqual(seen[0][1],10.0)



class WiredRuntimeRegressionTests(unittest.TestCase):
    def make_runtime(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('G3\n')
        return MeshRuntime(TOPO,nid)

    def fake_run_factory(self, commands):
        def fake_run(command, timeout=2.0, cwd=None, env=None):
            commands.append(list(command))
            if command[:4] == ['nmcli','-t','-f','GENERAL.STATE,GENERAL.CONNECTION']:
                return {'ok':True,'stdout':'GENERAL.STATE:100 (connected)\nGENERAL.CONNECTION:Wired connection 1','stderr':'','elapsed_ms':1}
            return {'ok':True,'stdout':'','stderr':'','elapsed_ms':1}
        return fake_run

    def test_g3_management_address_is_never_replaced(self):
        r=self.make_runtime(); commands=[]
        with mock.patch.object(slb_meshd,'carrier',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=['10.15.11.149/23']), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run_factory(commands)):
            result=r.ensure_wired()
        self.assertTrue(result['ok'])
        self.assertIn(['ip','addr','add','172.20.32.1/30','dev','eth0'],commands)
        self.assertFalse(any('replace' in c or 'flush' in c for cmd in commands for c in cmd))
        self.assertFalse(any(cmd[:5]==['nmcli','device','set','eth0','managed'] and cmd[-1]=='no' for cmd in commands))

    def test_g3_no_carrier_makes_no_eth0_write(self):
        r=self.make_runtime(); commands=[]
        with mock.patch.object(slb_meshd,'carrier',return_value=False), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=[]), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run_factory(commands)):
            result=r.ensure_wired()
        self.assertEqual(result.get('waiting'),'carrier')
        self.assertFalse(any(cmd[:2]==['ip','addr'] for cmd in commands))
        self.assertFalse(any(cmd[:3]==['ip','link','set'] for cmd in commands))

    def test_g3_boot_with_carrier_waits_for_dhcp(self):
        r=self.make_runtime(); commands=[]
        with mock.patch.object(slb_meshd,'carrier',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=[]), \
             mock.patch.object(slb_meshd,'run',side_effect=self.fake_run_factory(commands)):
            result=r.ensure_wired()
        self.assertEqual(result.get('waiting'),'management_dhcp')
        self.assertFalse(any(cmd[:2]==['ip','addr'] for cmd in commands))

    def test_g3_p2p_sets_nm_unmanaged_before_static_address(self):
        r=self.make_runtime(); commands=[]
        r._wired_last_carrier=True
        r._wired_probe_until=slb_meshd.monotonic()-1
        def fake_run(command, timeout=2.0, cwd=None, env=None):
            commands.append(list(command))
            if command[:4] == ['nmcli','-t','-f','GENERAL.STATE,GENERAL.CONNECTION']:
                return {'ok':True,'stdout':'GENERAL.STATE:30 (disconnected)\nGENERAL.CONNECTION:--','stderr':'','elapsed_ms':1}
            return {'ok':True,'stdout':'','stderr':'','elapsed_ms':1}
        with mock.patch.object(slb_meshd,'carrier',return_value=True), \
             mock.patch.object(slb_meshd,'interface_ipv4',return_value=[]), \
             mock.patch.object(slb_meshd,'run',side_effect=fake_run):
            result=r.ensure_wired()
        self.assertTrue(result['ok'])
        nm_index=commands.index(['nmcli','device','set','eth0','managed','no'])
        ip_index=commands.index(['ip','addr','add','172.20.32.1/30','dev','eth0'])
        self.assertLess(nm_index,ip_index)

class ResolverTests(unittest.TestCase):
    def make_runtime(self,node):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h:
            h.write(node+'\n')
        return MeshRuntime(TOPO,nid)
    def test_Tt_active_g_resolution(self):
        r=self.make_runtime('Tt'); r.active_g_id='G1'
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('192.168.1.213',6001))
        r.active_g_id='G2'
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('192.168.1.214',6001))
    def test_T1_has_only_G3_resolution(self):
        r=self.make_runtime('T1'); r.active_g_id='G3'
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('192.168.1.215',6001))
    def test_G1_branch_resolves_primary_and_backup(self):
        r=self.make_runtime('G1')
        r.branch_status['mode']='primary'
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('172.20.12.2',6002))
        r.branch_status['mode']='backup'
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('192.168.1.103',6001))
    def test_G3_to_Tr(self):
        r=self.make_runtime('G3')
        self.assertEqual(r.resolve_next(r.cfg['business']['next'])[:2],('192.168.1.105',6003))


class BranchGuardRegressionTests(unittest.TestCase):
    def make_runtime(self,node):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write(node+'\n')
        return MeshRuntime(TOPO,nid)

    def test_G1_defaults_to_backup_until_T1_health_is_confirmed(self):
        r=self.make_runtime('G1')
        self.assertEqual(r.branch_effective_mode(),'backup')

    def test_G1_switches_backup_after_two_unhealthy_reports(self):
        r=self.make_runtime('G1')
        r.branch_status['mode']='primary'
        r._apply_branch_report({'healthy':False,'reason':'primary_rssi_low'})
        self.assertEqual(r.branch_status['mode'],'primary')
        r._apply_branch_report({'healthy':False,'reason':'primary_rssi_low'})
        self.assertEqual(r.branch_status['mode'],'backup')

    def test_G1_returns_primary_only_after_stable_health(self):
        r=self.make_runtime('G1')
        r.branch_status['mode']='backup'
        needed=r.branch_cfg()['healthy_consecutive']
        for _ in range(needed-1): r._apply_branch_report({'healthy':True,'reason':'primary_healthy'})
        self.assertEqual(r.branch_status['mode'],'backup')
        r._apply_branch_report({'healthy':True,'reason':'primary_healthy'})
        self.assertEqual(r.branch_status['mode'],'primary')

    def test_manual_branch_override_is_reversible(self):
        r=self.make_runtime('G1')
        self.assertTrue(r.set_branch_override('primary')['ok'])
        self.assertEqual(r.branch_effective_mode(),'primary')
        self.assertTrue(r.set_branch_override('backup')['ok'])
        self.assertEqual(r.branch_effective_mode(),'backup')
        self.assertTrue(r.set_branch_override('auto')['ok'])
        self.assertEqual(r.branch_effective_mode(),r.branch_status['mode'])

    def test_T1_has_no_G2_failover_candidate(self):
        r=self.make_runtime('T1')
        self.assertEqual([c['g_id'] for c in ordered_candidates(r.cfg)], ['G3'])



class StableBaseSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gtext=open(os.path.join(ROOT,'vendor','load_gt_gext.sh'),encoding='utf-8').read(); cls.dtext=open(os.path.join(ROOT,'app','slb_meshd.py'),encoding='utf-8').read(); cls.itext=open(os.path.join(ROOT,'install.sh'),encoding='utf-8').read()
    def test_g_extension_has_no_runtime_rmmod(self): self.assertNotIn('rmmod ',self.gtext)
    def test_g_extension_is_g_only(self): self.assertIn('only supports gnode0/gnode1/gnode2',self.gtext); self.assertIn('gnode1_cfg=',self.gtext); self.assertIn('gnode2_cfg=',self.gtext)
    def test_tnode_loader_is_original_vendor(self):
        top=json.load(open(TOPO,encoding='utf-8')); self.assertEqual(top['global']['radio_loaders']['tnode'],'/data/load_gt.sh'); self.assertEqual(top['global']['radio_loaders']['gnode'],'/data/load_gt_gext.sh')
    def test_runtime_has_vendor_integrity_gate(self): self.assertIn('def vendor_integrity',self.dtext); self.assertIn('VENDOR_DATA_CORRUPT',self.dtext); self.assertIn('radio startup fault latched',self.dtext)
    def test_no_automatic_driver_reload_after_start_failure(self): self.assertNotIn('Keep retrying; service must survive dongle insertion',self.dtext); self.assertIn('automatic driver reload disabled',self.dtext)
    def test_install_repairs_vendor_files_atomically(self): self.assertIn('[vendor] REPAIR',self.itext); self.assertIn('os.replace(tmp,target)',self.itext); self.assertIn('vendor_manifest.json',self.itext)
    def test_recovery_tool_does_not_rmmod(self):
        t=open(os.path.join(ROOT,'tools','radio_recovery.sh'),encoding='utf-8').read(); self.assertNotIn('rmmod ',t); self.assertIn('reboot',t)
    def test_runtime_integrity_rejects_zero_byte_driver(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write('T2\n')
        r=MeshRuntime(TOPO,nid)
        bad=os.path.join(td.name,'gt_gf61.ko')
        open(bad,'wb').close()
        manifest={'files':{'gt_gf61.ko':{'path':bad,'sha256':'00'*32,'size':1511512}}}
        with mock.patch.object(slb_meshd,'load_json',return_value=manifest):
            v=r.vendor_integrity()
        self.assertFalse(v['ok'])
        self.assertIn('gt_gf61.ko:mismatch',v['failures'])

    def test_reference_manifest_matches_packaged_files(self):
        import hashlib
        m=json.load(open(os.path.join(ROOT,'vendor','vendor_manifest.json'),encoding='utf-8'))
        for name,spec in m['files'].items():
            d=open(os.path.join(ROOT,'vendor','reference',name),'rb').read(); self.assertEqual(len(d),spec['size']); self.assertEqual(hashlib.sha256(d).hexdigest(),spec['sha256'])


class DataPlaneGuardRegressionTests(unittest.TestCase):
    def make_runtime(self,node):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        nid=os.path.join(td.name,'node_id')
        with open(nid,'w',encoding='utf-8') as h: h.write(node+'\n')
        return MeshRuntime(TOPO,nid)

    @staticmethod
    def g3_users():
        return {'command_ok':True,'user_num':2,'users':[
            {'user_idx':2,'mac':'d4:xx:xx:xx:8f:02'},
            {'user_idx':1,'mac':'d4:xx:xx:xx:8f:05'}]}

    def test_gnode_masked_users_map_to_t1_and_tr(self):
        r=self.make_runtime('G3')
        peers=r.gnode_radio_peers(self.g3_users())
        self.assertEqual([x['node_id'] for x in peers],['T1','Tr'])
        self.assertEqual([x['ip'] for x in peers],['192.168.1.102','192.168.1.105'])

    def test_one_live_gnode_peer_is_degraded_not_rebooted(self):
        r=self.make_runtime('G3')
        def probe(host,device,timeout_sec=None):
            return {'ok':host.endswith('.102'),'host':host,'rtt_ms':2.0,'error':None if host.endswith('.102') else 'timeout'}
        with mock.patch.object(r,'view_users',return_value=self.g3_users()), \
             mock.patch.object(r,'probe_peer',side_effect=probe), \
             mock.patch.object(r,'request_safe_reboot') as reboot:
            out=r.gnode_dataplane_cycle()
        self.assertTrue(out['ok']); self.assertEqual(out['state'],'DEGRADED'); reboot.assert_not_called()

    def test_global_zombie_signature_reboots_only_after_confirmation(self):
        r=self.make_runtime('G3')
        fail={'ok':False,'rtt_ms':250.0,'error':'timeout'}
        with mock.patch.object(r,'view_users',return_value=self.g3_users()), \
             mock.patch.object(r,'probe_peer',return_value=fail), \
             mock.patch.object(r,'clear_neighbor'), \
             mock.patch.object(r,'read_rssi',return_value={'ok':False,'raw':'cfg:[FAIL]'}), \
             mock.patch.object(r,'view_mcs_health',return_value={'ok':False,'raw':'alg:[FAIL]'}), \
             mock.patch.object(r,'request_safe_reboot',return_value=True) as reboot:
            outs=[r.gnode_dataplane_cycle() for _ in range(4)]
        self.assertFalse(outs[2].get('confirmed_global_stall'))
        self.assertTrue(outs[3].get('confirmed_global_stall'))
        reboot.assert_called_once()

    def test_probe_failure_with_healthy_radio_metrics_never_auto_reboots(self):
        r=self.make_runtime('G3')
        fail={'ok':False,'rtt_ms':250.0,'error':'timeout'}
        with mock.patch.object(r,'view_users',return_value=self.g3_users()), \
             mock.patch.object(r,'probe_peer',return_value=fail), \
             mock.patch.object(r,'clear_neighbor'), \
             mock.patch.object(r,'read_rssi',return_value={'ok':True,'rssi_dbm':-40}), \
             mock.patch.object(r,'view_mcs_health',return_value={'ok':True,'raw':'ul_mcs[12], dl_mcs[12]'}), \
             mock.patch.object(r,'request_safe_reboot') as reboot:
            outs=[r.gnode_dataplane_cycle() for _ in range(6)]
        self.assertTrue(all(not x.get('confirmed_global_stall',False) for x in outs))
        reboot.assert_not_called()

    def test_tnode_hidden_data_failure_uses_backup_g(self):
        r=self.make_runtime('Tt'); r.active_g_id='G1'; r.active_bssid='88:66:55:44:11:00'
        r._dp_peer_failures['G1']=2
        fail={'ok':False,'rtt_ms':250.0,'error':'timeout'}
        with mock.patch.object(r,'probe_peer',return_value=fail), \
             mock.patch.object(r,'clear_neighbor'), \
             mock.patch.object(r,'fast_switch',return_value={'ok':True}) as sw:
            out=r.tnode_dataplane_cycle()
        self.assertTrue(out['ok']); self.assertEqual(out['recovered'],'fast_failover')
        self.assertEqual(sw.call_args[0][0]['g_id'],'G2')

    def test_single_candidate_tnode_rejoins_without_scan(self):
        r=self.make_runtime('T2'); r.active_g_id='G1'; r.active_bssid='88:66:55:44:11:00'
        r._dp_peer_failures['G1']=2
        fail={'ok':False,'rtt_ms':250.0,'error':'timeout'}
        with mock.patch.object(r,'probe_peer',return_value=fail), \
             mock.patch.object(r,'clear_neighbor'), \
             mock.patch.object(r,'direct_join',return_value={'ok':True}) as join, \
             mock.patch.object(r,'scan_candidates') as scan:
            out=r.tnode_dataplane_cycle()
        self.assertTrue(out['ok']); self.assertEqual(out['recovered'],'direct_rejoin')
        join.assert_called_once(); scan.assert_not_called()


    def test_gnode_load_spike_recovers_by_confirm_without_neighbor_flush(self):
        r=self.make_runtime('G3')
        r._gnode_all_failures=2
        fail={'ok':False,'rtt_ms':500.0,'error':'timeout'}
        good={'ok':True,'rtt_ms':24.0,'error':None}
        # Normal cycle probes both peers and misses; confirmation burst succeeds.
        with mock.patch.object(r,'view_users',return_value=self.g3_users()), \
             mock.patch.object(r,'probe_peer',side_effect=[fail,fail]), \
             mock.patch.object(r,'confirm_probe',side_effect=[good,good]), \
             mock.patch.object(r,'clear_neighbor') as clear, \
             mock.patch.object(r,'request_safe_reboot') as reboot:
            out=r.gnode_dataplane_cycle()
        self.assertTrue(out['ok'],out)
        self.assertEqual(out['recovered'],'confirm_probe')
        clear.assert_not_called(); reboot.assert_not_called()

    def test_gnode_neighbor_refresh_requires_failed_or_incomplete_neighbor(self):
        r=self.make_runtime('G3')
        r._gnode_all_failures=2
        fail={'ok':False,'rtt_ms':500.0,'error':'timeout'}
        healthy_neighbor={'ok':True,'state':'STALE','raw':'','refreshable':False}
        with mock.patch.object(r,'view_users',return_value=self.g3_users()), \
             mock.patch.object(r,'probe_peer',side_effect=[fail,fail]), \
             mock.patch.object(r,'confirm_probe',return_value=fail), \
             mock.patch.object(r,'neighbor_health',return_value=healthy_neighbor), \
             mock.patch.object(r,'clear_neighbor') as clear, \
             mock.patch.object(r,'read_rssi',return_value={'ok':True,'rssi_dbm':-40}), \
             mock.patch.object(r,'view_mcs_health',return_value={'ok':True,'raw':'ul_mcs[12], dl_mcs[12]'}), \
             mock.patch.object(r,'request_safe_reboot') as reboot:
            out=r.gnode_dataplane_cycle()
        self.assertFalse(out['ok'])
        clear.assert_not_called(); reboot.assert_not_called()

    def test_tnode_load_spike_does_not_false_failover(self):
        r=self.make_runtime('T1'); r.active_g_id='G3'; r.active_bssid='88:66:55:44:33:00'
        r._dp_peer_failures['G3']=2
        fail={'ok':False,'rtt_ms':500.0,'error':'timeout'}
        good={'ok':True,'rtt_ms':21.0,'error':None}
        with mock.patch.object(r,'probe_peer',return_value=fail), \
             mock.patch.object(r,'confirm_probe',return_value=good), \
             mock.patch.object(r,'clear_neighbor') as clear, \
             mock.patch.object(r,'fast_switch') as sw:
            out=r.tnode_dataplane_cycle()
        self.assertTrue(out['ok'],out)
        self.assertEqual(out['recovered'],'confirm_probe')
        clear.assert_not_called(); sw.assert_not_called()

    def test_recovery_action_is_current_not_sticky_history(self):
        r=self.make_runtime('G3')
        good={'ok':True,'rtt_ms':10.0}
        r._set_dataplane_summary('ALIVE','neighbor-refresh',0,probe=good,recovery_action='NEIGHBOR_REFRESH')
        self.assertEqual(r.dataplane_stats['recovery_action'],'NEIGHBOR_REFRESH')
        self.assertEqual(r.dataplane_stats['last_recovery_action'],'NEIGHBOR_REFRESH')
        self.assertEqual(r.dataplane_stats['recovery_count'],1)
        r._set_dataplane_summary('ALIVE','2/2 radio peers',0,probe=good)
        self.assertIsNone(r.dataplane_stats['recovery_action'])
        self.assertEqual(r.dataplane_stats['last_recovery_action'],'NEIGHBOR_REFRESH')
        self.assertEqual(r.dataplane_stats['recovery_count'],1)

    def test_watchdog_config_is_load_tolerant(self):
        top=json.load(open(TOPO,encoding='utf-8'))
        cfg=top['global']['dataplane_watchdog']
        self.assertGreaterEqual(cfg['probe_timeout_sec'],0.5)
        self.assertGreaterEqual(cfg['confirm_probe_attempts'],3)
        self.assertGreaterEqual(cfg['confirm_probe_timeout_sec'],0.6)

    def test_auto_reboot_guard_rate_limits_restart_storm(self):
        r=self.make_runtime('G3')
        with mock.patch.object(r,'_read_recovery_guard',return_value={'timestamps':[slb_meshd.now()]}):
            allowed,detail=r._auto_reboot_allowed()
        self.assertFalse(allowed); self.assertEqual(detail['max'],1)

    def test_tr_heartbeat_marks_large_clock_skew_without_affecting_receive_time(self):
        r=self.make_runtime('Tr')
        packet={'origin':'G2','type':'heartbeat','origin_status':{'timestamp':100.0},'visited':['G2','T2','G3','Tr'],'hops':[]}
        with mock.patch.object(slb_meshd,'now',return_value=1000.0): r.accept_control_sink(packet)
        node=r.live_nodes['G2']; self.assertTrue(node['clock_warning']); self.assertEqual(node['clock_skew_sec'],900.0)

    def test_bundled_udp_source_uses_deadline_pacing(self):
        text=open(os.path.join(ROOT,'tools','udp_source.py'),encoding='utf-8').read()
        self.assertIn('target=start+seq*interval', text)
        self.assertIn('actual_pps=', text)
        self.assertNotIn('time.sleep(max(0,1/a.pps))', text)

    def test_install_has_socket_buffers_and_usb_power_hardening(self):
        text=open(os.path.join(ROOT,'install.sh'),encoding='utf-8').read()
        self.assertIn('net.core.rmem_max=4194304',text)
        self.assertIn('net.core.wmem_max=4194304',text)
        self.assertIn('net.core.netdev_max_backlog=4096',text)
        self.assertIn('90-slb-gf61-power.rules',text)
        self.assertIn('ATTR{power/control}="on"',text)

    def test_viewer_distinguishes_dataplane_dead_from_heartbeat_fresh(self):
        text=open(os.path.join(ROOT,'app','slb_topology_viewer.py'),encoding='utf-8').read()
        self.assertIn("dp==='DEAD'",text)
        self.assertIn('DP=${dpState(id)',text)
        self.assertIn('路由追踪已过期',text)

    def test_viewer_uses_ppt_strict_cross_links(self):
        text=open(os.path.join(ROOT,'app','slb_topology_viewer.py'),encoding='utf-8').read()
        self.assertIn("['G1','T2','wireless']", text)
        self.assertIn("['G2','T3','wireless']", text)
        self.assertNotIn("['T1','G2','wireless']", text)
        self.assertNotIn("['T2','G3','wireless']", text)

    def test_atomic_state_files_are_local_desktop_readable(self):
        text=open(os.path.join(ROOT,'app','slb_common.py'),encoding='utf-8').read()
        self.assertIn('os.chmod(path, 0o644)', text)

    def test_no_runtime_kernel_module_recovery_added(self):
        text=open(os.path.join(ROOT,'app','slb_meshd.py'),encoding='utf-8').read()
        self.assertNotIn('rmmod ',text)
        self.assertIn('GF61_GLOBAL_DATAPLANE_STALL',text)
        self.assertIn('systemctl", "reboot',text)


if __name__=='__main__': unittest.main(verbosity=2)
