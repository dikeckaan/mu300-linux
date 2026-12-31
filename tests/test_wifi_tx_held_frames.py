"""The data frames the SC2355 (PCIe) holds when it loses its power, run as C on the host: the driver's own message
pool, buffer pool, flush, release and power functions are cut out of upstream/modules/sprd_wlan_combo and compiled
against stub kernel primitives, so the tests exercise the real code, not a copy of it.

- A chip that was reset or switched off never returns the frames it held: they are taken back, with their TX credit,
  once it is off. Not while Bluetooth keeps it powered.
- The flush with the bus down took free_lock twice; the stub locks stop the test on that.
- A flushed message kept the pointer to the buffer it had just freed.

Needs a host C compiler and Linux; skipped without them. Nothing here ran on a device."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

WLAN = TOP / 'upstream' / 'modules' / 'sprd_wlan_combo'


def function(text, name):
    m = re.search(r'(?m)^(?:(?:static|inline)\s+)*(?:int|void)\s+' + re.escape(name) + r'\(', text)
    if not m:
        raise AssertionError(f'{name}() is not in the driver')
    return text[m.start():text.index('\n}', m.start()) + 2]


def structure(text, name):
    start = text.index(f'\nstruct {name} {{')
    return text[start:text.index(';\n', text.index('\n}', start)) + 2]


# A lock that is taken twice, or bottom halves let go with interrupts off, stops the test: both hang or warn on a
# device.
KERNEL = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define __packed __attribute__((packed))
#define unlikely(x) (x)
#define pr_info(...) ((void)0)
#define pr_err(...) ((void)0)
#define pr_debug(...) ((void)0)
#define pr_debug_ratelimited(...) ((void)0)
#define GFP_KERNEL 0
#define LINUX_VERSION_CODE 2
#define KERNEL_VERSION(a,b,c) 1
#define TASK_UNINTERRUPTIBLE 2
#define DMA_TO_DEVICE 1
#define kzalloc(n,f) calloc(1,(n))
#define kfree free
typedef unsigned char u8; typedef unsigned short u16;
typedef struct { int v; } atomic_t;
static inline int atomic_read(atomic_t *a) { return a->v; }
static inline void atomic_set(atomic_t *a, int n) { a->v=n; }
static inline void atomic_add(int n, atomic_t *a) { a->v+=n; }
static inline void atomic_sub(int n, atomic_t *a) { a->v-=n; }
static inline void atomic_dec(atomic_t *a) { a->v--; }
static inline void atomic_inc(atomic_t *a) { a->v++; }
struct list_head { struct list_head *next, *prev; };
#define LIST_HEAD(n) struct list_head n={&n,&n}
static inline void INIT_LIST_HEAD(struct list_head *h) { h->next=h->prev=h; }
static inline int list_empty(const struct list_head *h) { return h->next==h; }
static inline void list_del(struct list_head *e) {
    e->prev->next=e->next; e->next->prev=e->prev; e->next=e->prev=NULL;
}
static inline void list_add_tail(struct list_head *e, struct list_head *h) {
    e->prev=h->prev; e->next=h; h->prev->next=e; h->prev=e;
}
static inline void list_splice_init(struct list_head *from, struct list_head *to) {
    if (list_empty(from)) return;
    from->prev->next=to->next; to->next->prev=from->prev; to->next=from->next; from->next->prev=to;
    INIT_LIST_HEAD(from);
}
#define list_entry(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define list_first_entry(h,t,m) list_entry((h)->next,t,m)
#define list_for_each_entry(p,h,m) \
    for (p=list_entry((h)->next,__typeof__(*p),m); &p->m!=(h); p=list_entry(p->m.next,__typeof__(*p),m))
#define list_for_each_entry_safe(p,n,h,m) \
    for (p=list_entry((h)->next,__typeof__(*p),m), n=list_entry(p->m.next,__typeof__(*p),m); \
         &p->m!=(h); p=n, n=list_entry(n->m.next,__typeof__(*p),m))
typedef struct { int held; } spinlock_t;
static int locks, irqs_off;
static inline void spin_lock_init(spinlock_t *l) { l->held=0; }
static inline void spin_lock_bh(spinlock_t *l) { assert(!l->held); l->held=1; locks++; }
static inline void spin_unlock_bh(spinlock_t *l) { assert(l->held && !irqs_off); l->held=0; locks--; }
#define spin_lock_irqsave(l,f) do { assert(!(l)->held); (l)->held=1; locks++; (f)=irqs_off; irqs_off=1; } while (0)
#define spin_unlock_irqrestore(l,f) do { assert((l)->held); (l)->held=0; locks--; irqs_off=(f); } while (0)
'''

TYPES = r'''
enum { SPRD_HW_SC2355_SDIO=2, SPRD_HW_SC2355_PCIE=3 };
enum { WCN_BUS_DOWN, WCN_BUS_UP };
enum { MARLIN_WIFI=2 };
enum { SPRD_AC_MAX=4, SPRD_MEMORY_FREE=0, SPRD_MEMORY_ALLOC=0x5a, LOC_BUFF_FREE=0, SPRD_MSG_EXIT_VAL=0x8000 };
enum sprd_mode { SPRD_MODE_NONE, SPRD_MODE_STATION, SPRD_MODE_AP, SPRD_MODE_MAX };
struct sk_buff { int unused; };
struct sprd_qos_peer_list { spinlock_t p_lock; };
struct qos_tx_t { atomic_t mode_list_num; };
struct txc_addr_buff { unsigned short number; };
'''

STUBS = r'''
struct sprd_hif;
struct sprd_hif_ops {
    int (*reset)(struct sprd_hif *); void (*free_msg_content)(struct sprd_msg *); void (*tx_release)(struct sprd_hif *);
};
struct platform_device { int dev; };
struct sprd_hif {
    struct sprd_hif_ops *ops; void *priv, *tx_mgmt; struct platform_device *pdev; atomic_t power_cnt;
    int exit, cp_asserted, hw_type;
};
struct sprd_priv { struct sprd_hif hif; };
struct tx_mgmt {
    struct sprd_hif *hif; struct sprd_msg_list tx_list_qos_pool; struct sprd_xmit_msg_list xmit_msg_list;
    struct qos_tx_t *tx_list[SPRD_MODE_MAX];
};
#define FRAMES 1024
static struct sprd_buf_mm buffers, *g_tx_buf=&buffers;
static struct sprd_priv priv;
static struct platform_device pdev;
static struct qos_tx_t idle;
static struct tx_mgmt tx;
static struct sprd_buf_node *nodes[FRAMES];
static int unmapped[FRAMES], freed_skbs, refrees, sleeps, bus, power, bluetooth, off_calls;
static void (*while_freeing)(void);
static void pcie_buf_mm_dump(void) { refrees++; }
static void dev_kfree_skb(void *skb) { assert(skb); freed_skbs++; }
static void *sc2355_mm_phys_to_virt(void *dev, unsigned long addr, int len, int direction, bool mh) {
    int i=(int)(addr/0x1000)-1;
    /* mapped once, with this length, and not under a lock */
    assert(dev==&pdev.dev && direction==DMA_TO_DEVICE && !mh && !locks && !irqs_off);
    assert(i>=0 && i<FRAMES && len==100+i && !unmapped[i]++);
    if (while_freeing) while_freeing();
    return NULL;
}
static void sc2355_flush_mode_txlist(struct tx_mgmt *t, enum sprd_mode mode) { assert(0); }
static void sc2355_tx_up(struct tx_mgmt *t) {}
static int sprdwcn_bus_get_status(void) { return bus; }
static void usleep_range_state(int a, int b, int c) { sleeps++; }
static int marlin_get_power(void) { return power; }
static unsigned int get_max_fw_tx_dscr(void) { return FRAMES; }
static unsigned int pcie_get_tx_buf_num(void) { return FRAMES; }
static int stop_marlin(int subsys) {
    assert(subsys==MARLIN_WIFI); off_calls++;
    if (!bluetooth) { power=0; bus=WCN_BUS_DOWN; }
    return 0;
}
static int start_marlin(int subsys);
static int sprd_hif_post_init(struct sprd_hif *h) { return 0; }
static void sprd_hif_post_deinit(struct sprd_hif *h) {}
static int sprd_sync_version(struct sprd_hif *h) { return 0; }
static void sprd_clean_work(void *p) {}
static void sprd_download_hw_param(struct sprd_hif *h) {}
'''

MODEL = r'''
static struct sprd_msg *get_msg(void) {   /* as sprd_alloc_msg() */
    struct sprd_msg *m=list_first_entry(&tx.tx_list_qos_pool.freelist,struct sprd_msg,list);
    assert(!list_empty(&tx.tx_list_qos_pool.freelist)); list_del(&m->list); atomic_inc(&tx.tx_list_qos_pool.ref);
    m->msglist=&tx.tx_list_qos_pool; m->xmit_msg_list=&tx.xmit_msg_list; return m;
}
static struct sprd_buf_node *get_node(void) {   /* as pcie_buf_mm_alloc() */
    struct sprd_buf_node *n=buffers.head;
    assert(n && buffers.free_num>0 && n->flag==SPRD_MEMORY_FREE);
    buffers.head=n->next; if (!--buffers.free_num) buffers.head=buffers.tail=NULL;
    n->next=NULL; n->flag=SPRD_MEMORY_ALLOC; return n;
}
/* The chip holds N frames. Every 16th found no buffer: it still has its skb and the address of an earlier frame. */
static void hand_over(int n) {
    memset(unmapped,0,sizeof(unmapped)); freed_skbs=0;
    for (int i=0;i<n;i++) {
        struct sprd_msg *m=get_msg();
        m->pcie_addr=0x1000UL*(i+1); m->len=100+i;
        if (i%16==15) { m->skb=(void *)&idle; m->pcie_addr=0x1000; } else m->node=get_node();
        list_add_tail(&m->list,&tx.xmit_msg_list.to_free_list); atomic_add(1,&tx.xmit_msg_list.free_num);
    }
}
static int held(void) { return atomic_read(&tx.xmit_msg_list.free_num); }
static int credit(void) { return sc2355_pcie_fc_test_send_num(&priv.hif,SPRD_MODE_AP,FRAMES); }
static void receipt(int n) {   /* the RX work's half of a receipt: the credit; the frames follow in sprd_work */
    struct txc_addr_buff b={.number=n}; sc2355_tx_free_data_num(&priv.hif,(unsigned char *)&b);
}
static void all_back(int n) {
    assert(list_empty(&tx.xmit_msg_list.to_free_list) && held()==0 && credit()==FRAMES);
    for (int i=0;i<FRAMES;i++) assert(unmapped[i]==(i<n && i%16!=15));
    assert(buffers.free_num==FRAMES && atomic_read(&tx.tx_list_qos_pool.ref)==0);
    assert(freed_skbs==n/16 && !refrees && !locks && !irqs_off);
}
/* as sc2355_reset() */
static int reset(struct sprd_hif *h) { h->exit=h->cp_asserted=0; tx_flush_data_txlist(h->tx_mgmt); return 0; }
static struct sprd_hif_ops ops={.reset=reset,.free_msg_content=pcie_free_msg_content,.tx_release=pcie_tx_release};
static void setup(void) {
    struct sprd_hif *h=&priv.hif;
    h->ops=&ops; h->priv=&priv; h->tx_mgmt=&tx; h->pdev=&pdev; h->hw_type=SPRD_HW_SC2355_PCIE; tx.hif=h;
    INIT_LIST_HEAD(&tx.xmit_msg_list.to_send_list); INIT_LIST_HEAD(&tx.xmit_msg_list.to_free_list);
    for (int i=0;i<SPRD_MODE_MAX;i++) tx.tx_list[i]=&idle;
    assert(!sprd_init_msg(FRAMES+8,&tx.tx_list_qos_pool));
    for (int i=0;i<FRAMES;i++) {
        nodes[i]=calloc(1,sizeof(*nodes[i])+2048);
        nodes[i]->flag=SPRD_MEMORY_ALLOC; pcie_free_tx_buf(nodes[i]);
    }
    assert(buffers.free_num==FRAMES && credit()==FRAMES);
}
'''


def driver():
    """the driver's own types and functions, in the order they need each other. A driver without the release is run as
    it is, so that the tests show what it does with the frames."""
    msg_h, msg_c, hif_h = ((WLAN / 'common' / n).read_text() for n in ('msg.h', 'msg.c', 'hif.h'))
    pcie_h, pcie_c, buf_h, buf_c, rx_c, tx_c = ((WLAN / 'sc2355' / n).read_text() for n in (
        'pcie.h', 'pcie.c', 'pcie_buf.h', 'pcie_buf.c', 'rx.c', 'tx.c'))
    types = [structure(msg_h, n) for n in ('sprd_msg_list', 'sprd_xmit_msg_list', 'sprd_msg')]
    types += [structure(buf_h, n) for n in ('sprd_buf_node', 'sprd_buf_mm')]
    no_op = ''
    release = [(pcie_c, 'pcie_free_held_msg'), (pcie_c, 'sc2355_pcie_release_held'), (pcie_c, 'pcie_tx_release'),
               (hif_h, 'sprd_hif_release_held')]
    if 'sc2355_pcie_release_held(' not in pcie_c:
        release = [(tx_c, 'sc2355_dequeue_tofreelist_buf')]
        no_op = '#define pcie_tx_release NULL'
    code = [function(text, name) for text, name in (
        (msg_c, 'sprd_init_msg'), (msg_c, 'sprd_free_msg'),
        (buf_c, 'pcie_buf_node_init'), (buf_c, 'pcie_buf_mm_free'), (buf_c, 'pcie_free_tx_buf'),
        (pcie_h, 'pcie_free_msg_content'),
        *release, (pcie_c, 'sprd_tx_free_txc_msg'), (pcie_c, 'sc2355_pcie_fc_test_send_num'),
        (rx_c, 'sc2355_tx_free_data_num'),
        (tx_c, 'tx_dequeue_data_msg'), (tx_c, 'sc2355_flush_tosendlist'), (tx_c, 'tx_flush_data_txlist'),
        (hif_h, 'sprd_hif_power_on'), (hif_h, 'sprd_hif_power_off'))]
    return '\n'.join([TYPES, *types, STUBS, no_op, *code])


class HeldFrames(unittest.TestCase):
    def run_c(self, main):
        cc = shutil.which('cc')
        if not cc or not sys.platform.startswith('linux'):
            self.skipTest('needs a host C compiler and Linux')
        with tempfile.TemporaryDirectory(prefix='mu300-held-') as tmp:
            src, exe = Path(tmp) / 'check.c', Path(tmp) / 'check'
            src.write_text(KERNEL + driver() + MODEL + main)
            p = subprocess.run([cc, '-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function',
                                '-fsanitize=address,undefined', str(src), '-o', str(exe)],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_a_chip_that_lost_its_power_gives_its_frames_and_credit_back(self):
        self.run_c(r'''
static int expect_held, starts, start_result;
static int start_marlin(int subsys) {
    assert(subsys==MARLIN_WIFI); starts++;
    assert(held()==expect_held);          /* released before the chip starts again */
    if (start_result) return start_result;
    power=1; bus=WCN_BUS_UP; return 0;
}
static struct sprd_msg *second;
static void again(void) {                 /* the TX thread's flush and a late receipt, in the middle of a release */
    while_freeing=NULL;
    ops.tx_release(&priv.hif);
    assert(sprd_tx_free_txc_msg(&tx,second)<0);
}
static void off(void) { atomic_set(&priv.hif.power_cnt,0); power=0; bus=WCN_BUS_DOWN; }
int main(void) {
    struct sprd_hif *h=&priv.hif;
    setup();
    /* the first power-on: nothing was ever handed over */
    off(); assert(!sprd_hif_power_on(h) && starts==1); all_back(0);

    /* a chip reset under load: the whole credit was with the chip */
    hand_over(FRAMES); assert(held()==FRAMES && credit()==0);
    second=list_entry(tx.xmit_msg_list.to_free_list.next->next,struct sprd_msg,list);
    off(); h->exit=h->cp_asserted=1; while_freeing=again;
    assert(!sprd_hif_power_on(h) && starts==2);
    all_back(FRAMES); assert(!sleeps && !h->exit);

    /* an ordinary off and on, one frame left behind; the start fails and is tried again */
    hand_over(1); off(); start_result=-1;
    assert(sprd_hif_power_on(h)==-ENODEV && atomic_read(&h->power_cnt)==0); all_back(1);
    start_result=0; assert(!sprd_hif_power_on(h)); all_back(1);
    ops.tx_release(h); all_back(1);       /* a second release has nothing to do */

    /* ten frames' credit is back already, but the power-off dropped the work that frees them: no credit twice */
    hand_over(40); receipt(10); assert(held()==30);
    sprd_hif_power_off(h); assert(off_calls==1 && !power); all_back(40);
    /* a receipt that the RX work reaches only now must not leave more credit than the chip has room for */
    receipt(5); assert(!sprd_hif_power_on(h)); all_back(40);

    /* a second interface, and a chip that Bluetooth kept powered: the frames are still the chip's */
    hand_over(3); expect_held=3; starts=0;
    assert(!sprd_hif_power_on(h) && atomic_read(&h->power_cnt)==2 && !starts && held()==3);
    atomic_set(&h->power_cnt,0); power=1; bus=WCN_BUS_DOWN;   /* the bus is down in system sleep too */
    assert(!sprd_hif_power_on(h) && starts==1 && held()==3);
    bluetooth=1; sprd_hif_power_off(h); assert(off_calls==2 && power && held()==3);

    /* Bluetooth goes off at this moment: the power state is cleared already, the card is still there */
    power=0; bus=WCN_BUS_UP; assert(!sprd_hif_power_on(h) && held()==3);
    /* and when it is off, before anything powers the chip on again */
    bluetooth=0; sprd_hif_power_off(h); assert(off_calls==3); all_back(3);

    /* a bus without the op, and one whose TX side was never set up */
    ops.tx_release=NULL; hand_over(2); expect_held=2; off(); assert(!sprd_hif_power_on(h) && held()==2);
    ops.tx_release=pcie_tx_release; h->tx_mgmt=NULL; off(); assert(!sprd_hif_power_on(h) && held()==2);
    return 0;
}
''')

    def test_the_flush_with_the_bus_down_takes_the_lock_once_and_returns_the_credit(self):
        self.run_c(r'''
static int start_marlin(int subsys) { return -1; }
int main(void) {
    setup(); hand_over(FRAMES); bus=WCN_BUS_DOWN; priv.hif.exit=1;
    tx_flush_data_txlist(&tx); all_back(FRAMES); assert(!sleeps);
    /* the bus is up: the frames may still come back, so it waits for them as before */
    hand_over(1); bus=WCN_BUS_UP; tx_flush_data_txlist(&tx); assert(held()==1 && sleeps==1000);
    return 0;
}
''')

    def test_a_flushed_message_does_not_keep_the_buffer_of_its_last_frame(self):
        self.run_c(r'''
static int start_marlin(int subsys) { return -1; }
static struct sprd_msg *queue(struct sprd_buf_node *node) {
    struct sprd_msg *m=get_msg();
    if (node) m->node=node; else m->skb=(void *)&idle;   /* copied into its buffer, or not yet */
    list_add_tail(&m->list,&tx.xmit_msg_list.to_send_list); return m;
}
int main(void) {
    static LIST_HEAD(used);
    setup();
    for (int i=0;i<FRAMES+7;i++) list_add_tail(&get_msg()->list,&used);   /* one left: the next frames all use it */
    /* copied, refused by the full ring, then flushed: its buffer goes back */
    struct sprd_buf_node *node=get_node(); struct sprd_msg *m=queue(node);
    sc2355_flush_tosendlist(&tx);
    assert(node->flag==SPRD_MEMORY_FREE && buffers.free_num==FRAMES);
    /* the chip now holds another frame in that buffer */
    while (buffers.head!=node) pcie_free_tx_buf(get_node());
    assert(get_node()==node);
    /* the same message, flushed before it was copied */
    assert(queue(NULL)==m); sc2355_flush_tosendlist(&tx);
    assert(node->flag==SPRD_MEMORY_ALLOC && buffers.free_num==FRAMES-1 && freed_skbs==1 && !refrees);
    return 0;
}
''')


if __name__ == '__main__':
    unittest.main()
