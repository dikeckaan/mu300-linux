"""wifi-start loads the WCN modules without modules.dep (K55); mu300-hw restarts the AP once the country is live (K15),
and makes a broken /etc/board.json again before the wifi-scripts read it (kanoqwq f6b0668d)."""
import subprocess
import sys
import unittest

from helpers import BIN, TOP, ShellTest

HW = TOP / 'openwrt' / 'overlay' / 'etc' / 'init.d' / 'mu300-hw'
OWBIN = TOP / 'openwrt' / 'overlay' / 'opt' / 'mu300' / 'bin'
BOARD_HOOK = TOP / 'openwrt' / 'overlay' / 'lib' / 'preinit' / '81_mu300_board_json'


class WifiStart(ShellTest):
    def run_start(self, shell, flat=(), extra=(), modprobe_ok=()):
        kmod = self.tmp / 'kmod'
        (kmod / 'extra').mkdir(parents=True, exist_ok=True)
        for m in flat:
            (kmod / (m + '.ko')).write_text('')
        for m in extra:
            (kmod / 'extra' / (m + '.ko')).write_text('')
        log = self.tmp / 'calls'
        log.write_text('')
        self.stub('depmod', 'true')
        self.stub('sleep', 'true')
        self.stub('ls', 'true')
        self.stub('modprobe', 'echo "modprobe $*" >> "$STUBLOG/calls"\n'
                  'case " pcie-sprd-misc pcie-sprd %s " in *" $1 "*) exit 0;; esac\nexit 1' % ' '.join(modprobe_ok))
        self.stub('insmod', 'echo "insmod $*" >> "$STUBLOG/calls"')
        env = {'PATH': '%s:/usr/bin:/bin' % self.stubs, 'STUBLOG': str(self.tmp), 'MU300_KMOD': str(kmod)}
        r = subprocess.run(shell + [str(BIN / 'wifi-start')], capture_output=True, text=True, env=env)
        return r, log.read_text()

    def test_modprobe_first(self):
        for shell in self.shells:
            with self.subTest(shell=shell):
                r, calls = self.run_start(shell, modprobe_ok=['wcn_bsp', 'sprd_wlan_combo'])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn('insmod', calls)

    def test_insmod_flat_when_modprobe_fails(self):
        for shell in self.shells:
            with self.subTest(shell=shell):
                r, calls = self.run_start(shell, flat=['wcn_bsp', 'sprd_wlan_combo'])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('insmod %s/kmod/wcn_bsp.ko' % self.tmp, calls)
                self.assertIn('insmod %s/kmod/sprd_wlan_combo.ko' % self.tmp, calls)

    def test_insmod_extra_dir(self):
        for shell in self.shells:
            with self.subTest(shell=shell):
                r, calls = self.run_start(shell, extra=['wcn_bsp', 'sprd_wlan_combo'])
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('insmod %s/kmod/extra/wcn_bsp.ko' % self.tmp, calls)

    def test_missing_module_exits_1(self):
        for shell in self.shells:
            with self.subTest(shell=shell):
                r, calls = self.run_start(shell, flat=['sprd_wlan_combo'])
                self.assertEqual(r.returncode, 1)
                self.assertIn('missing wcn_bsp.ko', r.stderr)
                self.assertNotIn('insmod', calls)


class HwBringup(unittest.TestCase):
    def test_wifi_restarted_once_after_country(self):
        s = HW.read_text()
        down, up = s.index('wifi down'), s.index('wifi up')
        self.assertLess(s.index('iw reg set'), down)
        self.assertLess(down, up)
        self.assertEqual(s.count('wifi down'), 1)
        self.assertEqual(s.count('wifi up'), 1)
        self.assertLess(up, s.index('\nstart()'))

    def test_board_json_checked_and_readiness_from_wifi_ready(self):
        s = HW.read_text()
        self.assertLess(s.index('openwrt-board-check'), s.index('/opt/mu300/bin/wifi-start'))
        body = s[s.index('ap_enabled_soon() {'):]
        self.assertIn('/opt/mu300/bin/wifi-ready', body)
        self.assertNotIn('hostapd.wlan0', body)       # a hotspot switched off has none: 20 s and a restart for nothing


class HwRestart(ShellTest):
    """hw_bringup itself, with every program it calls stubbed: the "no restart" shortcut needs the country live
    (kanoqwq's f0b5ad43) and a settings file it could read."""
    def run_hw(self, shell, country='DE', live=True, md5='abc  /etc/config/wireless'):
        s = HW.read_text()
        body = s[s.index('hw_bringup() {'):s.index('\nstart()')].replace('/opt/mu300/bin/', f'{self.stubs}/')
        for name in ('regdb-load', 'openwrt-board-check', 'wifi-start', 'extra-modules', 'zram-start',
                     'openwrt-wifi-config', 'openwrt-wifi-wpa2-only', 'wifi-ready'):
            self.stub(name, 'exit 0')
        self.stub('mu300-nfc', 'exit 1')
        self.stub('busybox', 'exit 0')
        self.stub('sleep', 'exit 0')
        self.stub('uci', f'echo "{country}"')
        self.stub('iw', f'[ "$1 $2" = "reg get" ] && {"echo country " + country + ": DFS-ETSI" if live else "echo country 00:"}; exit 0')
        self.stub('md5sum', f'echo "{md5}"' if md5 else 'exit 1')
        self.stub('wifi', 'echo "wifi $1" >> "$STUBLOG/wifi.log"')
        (self.tmp / 'wifi.log').unlink(missing_ok=True)
        r = self.sh(shell, body + '\nhw_bringup\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        p = self.tmp / 'wifi.log'
        return p.read_text().split() if p.exists() else []

    def test_restarted_only_when_needed(self):
        for shell in self.each_shell():
            self.assertEqual(self.run_hw(shell), [])                                   # live, unchanged, ready
            self.assertEqual(self.run_hw(shell, live=False), ['wifi', 'down', 'wifi', 'up'])  # world rules still
            self.assertEqual(self.run_hw(shell, md5=None), ['wifi', 'down', 'wifi', 'up'])    # unreadable settings
            self.assertEqual(self.run_hw(shell, country=''), [])                       # no country to wait for


class BoardCheck(ShellTest):
    """openwrt-board-check, with ucode's JSON check played by Python (the real one ran in the OpenWrt 25.12 image)."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / 'root'
        (self.root / 'etc').mkdir(parents=True)
        self.board = self.root / 'etc' / 'board.json'
        parser = self.stubs / 'ucode'
        parser.write_text('#!%s\nimport json, sys\nif len(sys.argv) < 4:\n    sys.exit(0)   # -e CODE, no file\n'
                          'try:\n    sys.exit(0 if isinstance(json.load(open(sys.argv[-1])), '
                          'dict) else 1)\nexcept Exception:\n    sys.exit(1)\n' % sys.executable)
        parser.chmod(0o755)
        self.stub('board_detect', 'printf \'{"model":{"id":"zte,u30air"}}\' > "$1"')
        self.stub('bad_detect', 'printf \'{"model":\' > "$1"')
        self.stub('sync', ':')

    def check(self, shell, detector='board_detect'):
        return self.script(shell, OWBIN / 'openwrt-board-check', MU300_SYSROOT=self.root,
                           MU300_BOARD_DETECTOR=self.stubs / detector)

    def leftovers(self):
        return sorted(p.name for p in self.board.parent.iterdir() if p.name != 'board.json')

    def test_valid_is_kept_whatever_it_holds(self):
        for shell in self.each_shell():
            self.board.write_text('{"custom": 1}')
            r = self.check(shell)
            self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)
            self.assertEqual(self.board.read_text(), '{"custom": 1}')

    def test_broken_is_made_again_and_kept_beside_it(self):
        for shell in self.each_shell():
            for old in ('{"model":{', '', '[1]'):
                for p in self.board.parent.iterdir():
                    p.unlink()
                self.board.write_text(old)
                r = self.check(shell)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.board.read_text(), '{"model":{"id":"zte,u30air"}}')
                kept = self.leftovers()
                self.assertEqual(len(kept), 1)
                self.assertTrue(kept[0].startswith('board.json.corrupt.'))
                self.assertEqual((self.board.parent / kept[0]).read_text(), old)

    def test_missing_is_made(self):
        for shell in self.each_shell():
            self.board.unlink(missing_ok=True)
            self.assertEqual(self.check(shell).returncode, 0)
            self.assertEqual(self.board.read_text(), '{"model":{"id":"zte,u30air"}}')
            self.assertEqual(self.leftovers(), [])
            self.board.unlink()

    def test_a_bad_rebuild_leaves_the_file_as_it_was(self):
        for shell in self.each_shell():
            self.board.write_text('[1]')
            r = self.check(shell, 'bad_detect')
            self.assertEqual(r.returncode, 1)
            self.assertIn('no valid JSON', r.stderr)
            self.assertEqual(self.board.read_text(), '[1]')
            self.assertEqual(self.leftovers(), [])
            r = self.check(shell, 'no_such_detector')
            self.assertEqual(r.returncode, 1)
            self.assertEqual(self.board.read_text(), '[1]')

    def test_a_symlink_is_not_replaced(self):
        for shell in self.each_shell():
            real = self.root / 'etc' / 'real'
            real.write_text('x')
            self.board.unlink(missing_ok=True)
            self.board.symlink_to('real')
            self.assertEqual(self.check(shell).returncode, 1)
            self.assertEqual(real.read_text(), 'x')
            self.board.unlink()
            real.unlink()

    def test_an_earlier_backup_is_never_in_the_way(self):
        # the script's PID can be an earlier boot's: that name and the next one are taken here
        for shell in self.each_shell():
            for mode in ('', '--preinit'):
                for p in self.board.parent.iterdir():
                    p.unlink()
                self.board.write_text('[1]')
                r = self.sh(shell, 'echo a > "$BOARD.corrupt.$$"; echo b > "$BOARD.corrupt.$(($$ + 1))"\n'
                            'exec %s "%s" %s' % (' '.join(shell), OWBIN / 'openwrt-board-check', mode), BOARD=self.board,
                            MU300_SYSROOT=self.root, MU300_BOARD_DETECTOR=self.stubs / 'board_detect')
                self.assertEqual(r.returncode, 0, (mode, r.stderr))
                self.assertEqual(sorted((self.board.parent / n).read_text() for n in self.leftovers()),
                                 ['[1]', 'a\n', 'b\n'], mode)

    # --- --preinit: before OpenWrt's 82_config_generate, which makes board.json, network and system when there is no
    # board.json
    def preinit(self, shell, parser='ucode'):
        return self.script(shell, OWBIN / 'openwrt-board-check', '--preinit', MU300_SYSROOT=self.root,
                           MU300_BOARD_UCODE=self.stubs / parser, MU300_BOARD_DETECTOR=self.stubs / 'board_detect')

    def test_preinit_sets_an_empty_or_broken_one_aside(self):
        # empty: what a first boot leaves that loses power after OpenWrt made it
        self.stub('sync', 'echo sync >> "$STUBLOG/syncs"')
        for shell in self.each_shell():
            for old in ('', '{"model":{', '[1]'):
                for p in [*self.board.parent.iterdir(), *self.tmp.glob('syncs')]:
                    p.unlink()
                self.board.write_text(old)
                r = self.preinit(shell)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn('OpenWrt makes it again', r.stdout)
                self.assertFalse(self.board.exists(), old)
                self.assertEqual([(self.board.parent / n).read_text() for n in self.leftovers()], [old] if old else [])
                self.assertEqual((self.tmp / 'syncs').read_text(), 'sync\n')

    def test_preinit_leaves_the_rest_alone(self):
        self.stub('no_ucode', 'exit 127')
        for shell in self.each_shell():
            self.board.unlink(missing_ok=True)
            r = self.preinit(shell)
            self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)
            self.assertFalse(self.board.exists())                   # none: OpenWrt makes it
            self.board.write_text('{"custom": 1}')
            r = self.preinit(shell)
            self.assertEqual((r.returncode, r.stdout), (0, ''), r.stderr)
            r = self.preinit(shell, 'no_ucode')                     # no answer is no verdict
            self.assertEqual(r.returncode, 1)
            self.assertIn('not checked', r.stderr)
            self.assertEqual((self.board.read_text(), self.leftovers()), ('{"custom": 1}', []))
            self.board.unlink()
            (self.root / 'real').write_text('x')
            self.board.symlink_to(self.root / 'real')
            self.assertEqual(self.preinit(shell).returncode, 0)
            self.assertTrue(self.board.is_symlink())

    def test_the_preinit_hook_comes_before_config_generate_and_tells_the_kernel_log(self):
        # preinit runs the hooks of a stage in the order of their files
        self.assertLess('80_mount_root', BOARD_HOOK.name)
        self.assertLess(BOARD_HOOK.name, '82_config_generate')
        body = BOARD_HOOK.read_text().replace('/opt/mu300/bin/', f'{self.stubs}/')
        body = body.replace('/dev/kmsg', f'{self.tmp}/kmsg')
        for shell in self.each_shell():
            for says, status in (('', 0), ('board.json was empty', 0), ('ucode does not run', 1)):
                (self.tmp / 'kmsg').write_text('')
                self.stub('openwrt-board-check', '[ "$*" = --preinit ] || exit 2\n'
                                                 f'[ -z "{says}" ] || echo "{says}" >&2\nexit {status}')
                r = self.sh(shell, 'boot_hook_add() { echo "$*"; }\n' + body + '\nmu300_board_json; echo on\n')
                self.assertEqual(r.stdout, 'preinit_main mu300_board_json\non\n', r.stderr)
                self.assertEqual((self.tmp / 'kmsg').read_text(), f'mu300-board: {says}\n' if says else '')


if __name__ == '__main__':
    unittest.main()


UAPSD = TOP / 'openwrt' / 'overlay' / 'etc' / 'uci-defaults' / '94-mu300-ap-uapsd'


class ApUapsd(ShellTest):
    """FINDINGS 203 (kanoqwq 2d3f7438): U-APSD off on every access point, a new configuration and a kept one; stations
    and the other options are left alone."""

    def test_new_configuration_has_it_off(self):
        self.assertIn("set wireless.ap0.uapsd='0'", (BIN / 'openwrt-wifi-config').read_text())

    def test_migration_sets_only_the_access_points(self):
        fns = self.tmp / 'functions.sh'
        # sections: ap0 (ap, no uapsd), ap1 (ap, uapsd 1), sta (sta), ap2 (ap, already 0)
        fns.write_text('''
config_load() { :; }
config_foreach() { for s in ap0 ap1 sta ap2; do "$1" "$s"; done; }
config_get() {
    case $2:$3 in
        sta:mode) v=sta ;; *:mode) v=ap ;;
        ap1:uapsd) v=1 ;; ap2:uapsd) v=0 ;; *) v= ;;
    esac
    eval "$1=\\$v"
}
''')
        script = self.tmp / 'uapsd'
        script.write_text(UAPSD.read_text().replace('. /lib/functions.sh', f'. "{fns}"')
                          .replace('/etc/config/wireless', str(fns)))
        self.stub('uci', 'echo "$*" >> "$STUBLOG/uci"')
        for shell in self.each_shell():
            (self.tmp / 'uci').unlink(missing_ok=True)
            r = self.sh(shell, f'. "{script}"')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((self.tmp / 'uci').read_text().splitlines(),
                             ['-q set wireless.ap0.uapsd=0', '-q set wireless.ap1.uapsd=0', 'commit wireless'])
