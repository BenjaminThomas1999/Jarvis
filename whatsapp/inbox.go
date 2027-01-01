package main

import (
	"database/sql"
	"strings"
	"time"

	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
)

func initInbox(db *sql.DB) error {
	_, err := db.Exec(`
 CREATE TABLE IF NOT EXISTS messages(
 chat TEXT, id TEXT, sender TEXT, name TEXT, sent INTEGER, kind TEXT, body TEXT,
 PRIMARY KEY(chat,id));
 CREATE INDEX IF NOT EXISTS recent ON messages(sent DESC);
 CREATE TABLE IF NOT EXISTS rooms(chat TEXT PRIMARY KEY, title TEXT);
 CREATE TABLE IF NOT EXISTS status(id INTEGER PRIMARY KEY, online INTEGER, heartbeat INTEGER, started INTEGER);
 INSERT OR IGNORE INTO status VALUES(1,0,0,unixepoch());`)
	return err
}

func maintain(db *sql.DB, online bool) error {
	if _, err := db.Exec("DELETE FROM messages WHERE sent < unixepoch()-30*86400"); err != nil {
		return err
	}
	_, err := db.Exec("UPDATE status SET online=?, heartbeat=unixepoch()", online)
	return err
}

func eligible(e *events.Message) bool {
	if e.Info.IsFromMe || e.Message == nil || e.IsEphemeral || e.IsViewOnce || e.IsViewOnceV2 || e.IsViewOnceV2Extension || e.Info.ID == "" {
		return false
	}
	switch e.Info.Chat.Server {
	case types.DefaultUserServer, types.HiddenUserServer, types.GroupServer, types.HostedServer, types.HostedLIDServer:
		return true
	}
	return false
}

// Return a searchable representation without fetching media or storing live locations.
func content(m *waE2E.Message) (string, string) {
	var ctx *waE2E.ContextInfo
	kind, body := "text", m.GetConversation()
	switch {
	case m.GetExtendedTextMessage() != nil:
		x := m.GetExtendedTextMessage()
		if x.GetViewOnce() {
			return "", ""
		}
		ctx = x.GetContextInfo()
		body = x.GetText()
	case m.GetImageMessage() != nil:
		x := m.GetImageMessage()
		if x.GetViewOnce() {
			return "", ""
		}
		ctx = x.GetContextInfo()
		kind, body = "image", x.GetCaption()
	case m.GetVideoMessage() != nil:
		x := m.GetVideoMessage()
		if x.GetViewOnce() {
			return "", ""
		}
		ctx = x.GetContextInfo()
		kind, body = "video", x.GetCaption()
	case m.GetAudioMessage() != nil:
		x := m.GetAudioMessage()
		if x.GetViewOnce() {
			return "", ""
		}
		ctx = x.GetContextInfo()
		kind = "audio"
	case m.GetDocumentMessage() != nil:
		x := m.GetDocumentMessage()
		ctx = x.GetContextInfo()
		kind, body = "document", strings.TrimSpace(x.GetFileName()+" "+x.GetCaption())
	case m.GetStickerMessage() != nil:
		ctx = m.GetStickerMessage().GetContextInfo()
		kind = "sticker"
	case m.GetPollCreationMessage() != nil:
		ctx = m.GetPollCreationMessage().GetContextInfo()
		kind, body = "poll", m.GetPollCreationMessage().GetName()
	case body == "":
		return "", ""
	}
	if ctx.GetExpiration() != 0 {
		return "", ""
	}
	return kind, body
}

func save(db *sql.DB, e *events.Message, name string) error {
	if !eligible(e) {
		return nil
	}
	chat := e.Info.Chat.ToNonAD().String()
	msg := e.Message
	if p := msg.GetProtocolMessage(); p != nil {
		id := p.GetKey().GetID()
		if id == "" {
			return nil
		}
		switch p.GetType() {
		case waE2E.ProtocolMessage_REVOKE:
			_, err := db.Exec("DELETE FROM messages WHERE chat=? AND id=?", chat, id)
			return err
		case waE2E.ProtocolMessage_MESSAGE_EDIT:
			kind, body := content(p.GetEditedMessage())
			if kind == "" {
				return nil
			}
			_, err := db.Exec("UPDATE messages SET kind=?,body=? WHERE chat=? AND id=?", kind, body, chat, id)
			return err
		}
		return nil
	}
	kind, body := content(msg)
	if kind == "" || e.Info.Timestamp.Before(time.Now().Add(-30*24*time.Hour)) {
		return nil
	}
	_, err := db.Exec("INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?)",
		chat, e.Info.ID, e.Info.Sender.ToNonAD().String(), name, e.Info.Timestamp.Unix(), kind, body)
	return err
}
