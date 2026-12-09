// SPDX-License-Identifier: GPL-2.0
/*
 * tcon_sram_load - VOLATILE SRAM-ONLY bitstream loader for Boox Tab X C (LFCPNX-100).
 *
 * NEVER writes SPI flash or eFUSEs (no 0x3A flash passthrough, no 0xF3/0xF8/0xF9).
 * Only uses volatile Lattice Nexus SSPI SRAM configuration opcodes:
 *   0xE0 (READ_ID), 0x3C (READ_STATUS), 0xC6 00 (ISC_ENABLE SRAM),
 *   0x0E 00 (ISC_ERASE SRAM), 0x46 (LSC_INIT_ADDRESS),
 *   0x7A (LSC_BITSTREAM_BURST), 0x26 (ISC_DISABLE), 0xFF (NOP).
 *
 * Rebooting the tablet always boots 100% untouched stock firmware from SPI flash.
 */
#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/kallsyms.h>
#include <linux/proc_fs.h>
#include <linux/spi/spi.h>
#include <linux/slab.h>
#include <linux/vmalloc.h>
#include <linux/delay.h>
#include <linux/mutex.h>
#include <linux/uaccess.h>
#include <linux/string.h>
#include <linux/ktime.h>
#include <linux/gpio/consumer.h>
#include "expected.h"

#define MAX_BIT_SIZE  0x300000
#define TX_CHUNK      4096
#define SPI_HZ        10000000

#define CTX_SPI       0x00
#define CTX_FLAG_A    0x20
#define CTX_GPIO_PROG 0x74
#define CTX_VCOM_OK   0x121
#define CTX_VCOM_VAL  0x124

static void (*p_slave_switch)(void *ctx, int on);
static void (*p_cs_hold)(struct spi_device *spi, int hold);
static int  (*p_read_reg)(struct spi_device *spi, u8 cmd, const u8 *op, u32 op_len, u8 *rx, u32 rx_len);
static int  (*p_write_reg)(struct spi_device *spi, u8 cmd, const u8 *op, u32 op_len, const u8 *tx, u32 tx_len);
static void (*p_geni_disable)(struct spi_device *spi);
static int  (*p_reg_backup)(void);
static int  (*p_reg_restore)(void);
static int  (*p_set_vcom)(int vcom);
static struct gpio_desc *(*p_gpio_to_desc)(unsigned int gpio);
static int  (*p_gpiod_dir_out)(struct gpio_desc *desc, int value);

static DEFINE_MUTEX(sram_lock);
static unsigned long slide;
static int checks_ok;
static void *ctx;
static struct spi_device *spi;
static u8 *bit_buf;
static size_t bit_len;
static char outbuf[4096];
static size_t outlen;

#define OLOG(fmt, ...) do { \
	outlen += scnprintf(outbuf + outlen, sizeof(outbuf) - outlen, fmt, ##__VA_ARGS__); \
	pr_info("tcon_sram: " fmt, ##__VA_ARGS__); } while (0)

static int verify_kernel(void)
{
	int i;
	unsigned long rt;

	rt = kallsyms_lookup_name("lfe5u_flash_read_vcom");
	if (!rt) return -ENOENT;
	slide = rt - IMG_SLIDE_REF;
	if (slide & 0xfff) return -EINVAL;

	for (i = 0; i < K_COUNT; i++) {
		struct ksym *k = &ksyms[i];
		k->rt = kallsyms_lookup_name(k->name);
		if (!k->rt || (k->rt - slide != k->img)) return -EINVAL;
		if (k->is_code && memcmp((void *)k->rt, k->code, NCODE)) return -EINVAL;
	}
	p_slave_switch  = (void *)ksyms[K_SLAVE_SWITCH].rt;
	p_cs_hold       = (void *)ksyms[K_CS_HOLD].rt;
	p_read_reg      = (void *)ksyms[K_READ_REG].rt;
	p_write_reg     = (void *)ksyms[K_WRITE_REG].rt;
	p_geni_disable  = (void *)kallsyms_lookup_name("spi_geni_disable_ext");
	p_reg_backup    = (void *)kallsyms_lookup_name("lfe5u_ctrl_reg_backup");
	p_reg_restore   = (void *)kallsyms_lookup_name("lfe5u_ctrl_reg_restore");
	p_set_vcom      = (void *)kallsyms_lookup_name("lfe5u_ctrl_set_vcom");
	p_gpio_to_desc  = (void *)kallsyms_lookup_name("gpio_to_desc");
	p_gpiod_dir_out = (void *)kallsyms_lookup_name("gpiod_direction_output_raw");

	if (!p_geni_disable || !p_reg_backup || !p_reg_restore || !p_set_vcom ||
	    !p_gpio_to_desc || !p_gpiod_dir_out) {
		OLOG("FAIL: extra symbol lookup failed\n");
		return -ENOENT;
	}

	ctx = *(void **)ksyms[K_G_LFE5U].rt;
	if (!ctx) return -ENODEV;
	spi = *(struct spi_device **)((u8 *)ctx + CTX_SPI);
	if (!spi || !spi->master || strcmp(dev_name(&spi->dev), "spi1.0") || spi_get_drvdata(spi) != ctx)
		return -ENODEV;
	if (*((u8 *)ctx + CTX_FLAG_A) != 1)
		return -EINVAL;

	OLOG("kernel checks ok (slide 0x%lx, gpio_prog=%d, vcom=%d)\n",
	     slide, *(int *)((u8 *)ctx + CTX_GPIO_PROG), *(int *)((u8 *)ctx + CTX_VCOM_VAL));
	return 0;
}

static int xfer_locked(const void *tx, void *rx, unsigned int len)
{
	struct spi_transfer t;
	struct spi_message m;

	memset(&t, 0, sizeof(t));
	t.tx_buf = tx;
	t.rx_buf = rx;
	t.len = len;
	t.speed_hz = SPI_HZ;
	spi_message_init(&m);
	spi_message_add_tail(&t, &m);
	return spi_sync_locked(spi, &m);
}

static int validate_bitstream(const u8 *b, size_t len)
{
	size_t i;
	if (len < 0x100000 || len > MAX_BIT_SIZE) return -EINVAL;
	if (memcmp(b, "LSCC", 4)) return -EINVAL;
	for (i = 4; i < 0x300; i++) {
		if (b[i] == 0xBF && b[i + 1] == 0xB3)
			return 0;
	}
	return -EINVAL;
}

static int run_sram_load(void)
{
	static const u8 op0[3] = { 0x00, 0x00, 0x00 };
	static const u8 op_nop[3] = { 0xFF, 0xFF, 0xFF };
	u8 *tx = NULL, *rx = NULL;
	int ret = 0, gpio_prog;
	size_t off;
	ktime_t t0 = ktime_get();

	if (!checks_ok) return -EPERM;
	if (validate_bitstream(bit_buf, bit_len)) {
		OLOG("ABORT: invalid bitstream (len=%zu)\n", bit_len);
		return -EINVAL;
	}

	tx = kmalloc(TX_CHUNK, GFP_KERNEL);
	rx = kmalloc(64, GFP_KERNEL);
	if (!tx || !rx) { ret = -ENOMEM; goto out_free; }

	/* Backup current I2C registers before halting FPGA */
	p_reg_backup();

	/* 1. Enter SSPI mode via vendor helper (PROGRAMN LOW + activation key) */
	p_slave_switch(ctx, 1);

	/* 2. Release PROGRAMN HIGH so FPGA stays in SSPI mode and can assert DONE */
	gpio_prog = *(int *)((u8 *)ctx + CTX_GPIO_PROG);
	if (gpio_prog >= 0 && gpio_prog < 0x500)
		p_gpiod_dir_out(p_gpio_to_desc(gpio_prog), 1);
	msleep(10);

	/* 3. Verify LFCPNX-100 IDCODE (0xE0 -> 01 0F 40 43) */
	memset(rx, 0, 16);
	ret = p_read_reg(spi, 0xE0, op0, 3, rx, 4);
	OLOG("IDCODE after PROGRAMN=1: ret=%d [%*ph]\n", ret, 4, rx);
	if (ret || rx[0] != 0x01 || rx[1] != 0x0f || rx[2] != 0x40 || rx[3] != 0x43) {
		OLOG("ABORT: IDCODE mismatch; falling back to flash boot\n");
		p_slave_switch(ctx, 0);
		ret = -EIO;
		goto out_free;
	}

	/* 4. ISC_ENABLE (0xC6, 00 00 00) - SRAM target */
	ret = p_write_reg(spi, 0xC6, op0, 3, NULL, 0);
	msleep(10);
	OLOG("ISC_ENABLE(SRAM): ret=%d\n", ret);

	/* 5. ISC_ERASE (0x0E, 00 00 00) - volatile SRAM ONLY */
	ret = p_write_reg(spi, 0x0E, op0, 3, NULL, 0);
	msleep(50);
	memset(rx, 0, 16);
	p_read_reg(spi, 0x3C, op0, 3, rx, 8);
	OLOG("STATUS after ISC_ERASE: [%*ph]\n", 8, rx);

	/* 6. LSC_INIT_ADDRESS (0x46, 00 00 00) */
	ret = p_write_reg(spi, 0x46, op0, 3, NULL, 0);
	if (ret) { OLOG("LSC_INIT_ADDRESS failed: %d\n", ret); goto out_err; }

	/* 7. LSC_BITSTREAM_BURST (0x7A, 00 00 00) + stream bitstream with CS held LOW */
	spi_bus_lock(spi->master);
	p_cs_hold(spi, 1);
	tx[0] = 0x7A; tx[1] = 0x00; tx[2] = 0x00; tx[3] = 0x00;
	ret = xfer_locked(tx, NULL, 4);
	for (off = 0; !ret && off < bit_len; ) {
		size_t chunk = min_t(size_t, TX_CHUNK, bit_len - off);
		memcpy(tx, bit_buf + off, chunk);
		ret = xfer_locked(tx, NULL, chunk);
		off += chunk;
	}
	p_cs_hold(spi, 0);
	spi_bus_unlock(spi->master);
	OLOG("BURST sent %zu bytes in %lld ms (ret=%d)\n",
	     off, ktime_ms_delta(ktime_get(), t0), ret);
	if (ret) goto out_err;

	/* 8. Check STATUS (0x3C) */
	msleep(20);
	memset(rx, 0, 16);
	p_read_reg(spi, 0x3C, op0, 3, rx, 8);
	OLOG("STATUS after BURST: [%*ph]\n", 8, rx);

	/* 9. ISC_DISABLE (0x26) + NOP (0xFF) to wake up User Mode */
	p_write_reg(spi, 0x26, op0, 3, NULL, 0);
	p_write_reg(spi, 0xFF, op_nop, 3, NULL, 0);
	msleep(20);
	memset(rx, 0, 16);
	p_read_reg(spi, 0x3C, op0, 3, rx, 8);
	OLOG("STATUS after ISC_DISABLE: [%*ph]\n", 8, rx);
	memset(rx, 0, 16);
	p_read_reg(spi, 0xC0, op0, 3, rx, 4);
	OLOG("USERCODE after ISC_DISABLE: [%*ph]\n", 4, rx);

	/* 10. Release SPI GENI and restore SPI-mux GPIOs */
	p_slave_switch(ctx, 0);
	msleep(250);

	/* 11. Restore VCOM (read-only cached value) and TCON I2C registers */
	if (*((u8 *)ctx + CTX_VCOM_OK))
		p_set_vcom(*(int *)((u8 *)ctx + CTX_VCOM_VAL));
	p_reg_restore();
	OLOG("DONE: SRAM load finished in %lld ms\n", ktime_ms_delta(ktime_get(), t0));
	goto out_free;

out_err:
	p_slave_switch(ctx, 0);
out_free:
	kfree(tx);
	kfree(rx);
	return ret;
}

static ssize_t data_write(struct file *f, const char __user *ubuf, size_t n, loff_t *pos)
{
	mutex_lock(&sram_lock);
	if (*pos == 0) bit_len = 0;
	if (*pos + n > MAX_BIT_SIZE) {
		mutex_unlock(&sram_lock);
		return -ENOSPC;
	}
	if (!bit_buf) {
		bit_buf = vmalloc(MAX_BIT_SIZE);
		if (!bit_buf) { mutex_unlock(&sram_lock); return -ENOMEM; }
	}
	if (copy_from_user(bit_buf + *pos, ubuf, n)) {
		mutex_unlock(&sram_lock);
		return -EFAULT;
	}
	*pos += n;
	if (*pos > bit_len) bit_len = *pos;
	mutex_unlock(&sram_lock);
	return n;
}

static ssize_t ctl_write(struct file *f, const char __user *ubuf, size_t n, loff_t *pos)
{
	char cmd[16] = { 0 };
	int ret;

	if (n == 0 || n > sizeof(cmd) - 1) return -EINVAL;
	if (copy_from_user(cmd, ubuf, n)) return -EFAULT;
	if (n && cmd[n - 1] == '\n') cmd[n - 1] = 0;
	mutex_lock(&sram_lock);
	if (!strcmp(cmd, "load")) ret = run_sram_load();
	else ret = -EINVAL;
	mutex_unlock(&sram_lock);
	return ret ? ret : n;
}

static ssize_t info_read(struct file *f, char __user *ubuf, size_t n, loff_t *pos)
{
	ssize_t r;
	mutex_lock(&sram_lock);
	r = simple_read_from_buffer(ubuf, n, pos, outbuf, outlen);
	mutex_unlock(&sram_lock);
	return r;
}

static const struct file_operations data_fops = { .owner = THIS_MODULE, .write = data_write };
static const struct file_operations ctl_fops  = { .owner = THIS_MODULE, .write = ctl_write };
static const struct file_operations info_fops = { .owner = THIS_MODULE, .read  = info_read };

static int __init ts_init(void)
{
	BUILD_BUG_ON(offsetof(struct spi_device, master) != 0x300);
	BUILD_BUG_ON(offsetof(struct spi_transfer, speed_hz) != 0x4c);
	BUILD_BUG_ON(sizeof(struct spi_transfer) != 0x60);

	checks_ok = (verify_kernel() == 0);
	if (!proc_create("tcon_sram_info", 0400, NULL, &info_fops) ||
	    !proc_create("tcon_sram_ctl",  0200, NULL, &ctl_fops)  ||
	    !proc_create("tcon_sram_data", 0200, NULL, &data_fops)) {
		remove_proc_entry("tcon_sram_info", NULL);
		remove_proc_entry("tcon_sram_ctl",  NULL);
		remove_proc_entry("tcon_sram_data", NULL);
		return -ENOMEM;
	}
	return 0;
}

static void __exit ts_exit(void)
{
	remove_proc_entry("tcon_sram_data", NULL);
	remove_proc_entry("tcon_sram_ctl",  NULL);
	remove_proc_entry("tcon_sram_info", NULL);
	vfree(bit_buf);
}

module_init(ts_init);
module_exit(ts_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Volatile SRAM-only bitstream loader for Tab X C LFCPNX-100");
