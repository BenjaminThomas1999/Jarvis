// A receive-only companion. No HTTP listener, commands from Jarvis, or send APIs.
package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"strings"
	"syscall"
	"time"

	_ "github.com/mattn/go-sqlite3"
	"go.mau.fi/whatsmeow"
	"go.mau.fi/whatsmeow/store/sqlstore"
	"go.mau.fi/whatsmeow/types/events"
)

const root = "/var/lib/jarvis-whatsapp/"

func pairPhone(ctx context.Context, c *whatsmeow.Client) error {
	info, err := os.Stdout.Stat()
	if err != nil || info.Mode()&os.ModeCharDevice == 0 {
		return errors.New("pair only in a private interactive terminal")
	}
	if c.Store.ID != nil {
		return errors.New("already paired")
	}
	qr, err := c.GetQRChannel(ctx)
	if err != nil {
		return err
	}
	if err = c.ConnectContext(ctx); err != nil {
		return err
	}
	for item := range qr {
		switch item.Event {
		case "code":
			fmt.Println("WhatsApp > Settings > Linked devices > Link a device")
			render := exec.CommandContext(ctx, "/usr/bin/qrencode", "-t", "ANSIUTF8", "-m", "2")
			render.Stdin = strings.NewReader(item.Code)
			render.Stdout = os.Stdout
			if err = render.Run(); err != nil {
				return fmt.Errorf("qrencode: %w", err)
			}
		case "success":
			fmt.Println("Linked. Start jarvis-whatsapp.service.")
			return nil
		default:
			return fmt.Errorf("pairing incomplete (%s)", item.Event)
		}
	}
	return errors.New("pairing stopped")
}

var needsPairing = errors.New("check Linked Devices and pair before starting the receiver")

func run() error {
	syscall.Umask(0077)
	if len(os.Args) != 2 || (os.Args[1] != "pair" && os.Args[1] != "receive") {
		return errors.New("usage: jarvis-whatsapp pair | receive")
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	store, err := sqlstore.New(ctx, "sqlite3", "file:"+root+"private/device.db?_foreign_keys=on&_busy_timeout=5000", nil)
	if err != nil {
		return err
	}
	defer store.Close()
	dev, err := store.GetFirstDevice(ctx)
	if err != nil {
		return err
	}
	c := whatsmeow.NewClient(dev, nil)
	c.ManualHistorySyncDownload = true
	c.DisableManualHistorySyncReceipt = true
	c.AutomaticMessageRerequestFromPhone = false
	defer c.Disconnect()
	if os.Args[1] == "pair" {
		return pairPhone(ctx, c)
	}
	if dev.ID == nil {
		return needsPairing
	}
	// The installer pre-creates this file with a read-only ACL for the CLI user.
	db, err := sql.Open("sqlite3", "file:"+root+"inbox/messages.db?mode=rw&_busy_timeout=5000&_journal_mode=DELETE&_secure_delete=on")
	if err != nil {
		return err
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	if err = initInbox(db); err != nil {
		return err
	}
	defer db.Exec("UPDATE status SET online=0")
	fatal := make(chan error, 1)
	fail := func(err error) {
		select {
		case fatal <- err:
		default:
		}
	}
	c.AddEventHandler(func(event any) {
		switch e := event.(type) {
		case *events.Connected:
			fmt.Println("Connected")
			go func() {
				timeout, cancel := context.WithTimeout(ctx, 25*time.Second)
				defer cancel()
				groups, err := c.GetJoinedGroups(timeout)
				if err != nil {
					fmt.Fprintln(os.Stderr, "Group names unavailable")
					return
				}
				for _, g := range groups {
					if _, err = db.ExecContext(ctx, "INSERT OR REPLACE INTO rooms VALUES (?,?)", g.JID.String(), g.Name); err != nil {
						return
					}
				}
			}()
		case *events.Disconnected:
			db.Exec("UPDATE status SET online=0")
		case events.PermanentDisconnect:
			fail(needsPairing)
		case *events.Message:
			if !eligible(e) {
				return
			}
			name := e.Info.PushName
			if v, err := dev.Contacts.GetContact(ctx, e.Info.Sender.ToNonAD()); err == nil && v.FullName != "" {
				name = v.FullName
			}
			if err := save(db, e, name); err != nil {
				fail(errors.New("could not store incoming event"))
			}
		}
	})
	if err = c.ConnectContext(ctx); err != nil {
		return errors.New("connection failed")
	}
	tick := time.NewTicker(30 * time.Second)
	defer tick.Stop()
	for {
		if err = maintain(db, c.IsConnected() && c.IsLoggedIn()); err != nil {
			return err
		}
		select {
		case <-ctx.Done():
			return nil
		case err = <-fatal:
			return err
		case <-tick.C:
		}
	}
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		if errors.Is(err, needsPairing) {
			os.Exit(78)
		}
		os.Exit(1)
	}
}
