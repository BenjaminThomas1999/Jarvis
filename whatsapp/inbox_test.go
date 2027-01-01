package main

import (
	"database/sql"
	"testing"
	"time"

	"go.mau.fi/whatsmeow/proto/waCommon"
	"go.mau.fi/whatsmeow/proto/waE2E"
	"go.mau.fi/whatsmeow/types"
	"go.mau.fi/whatsmeow/types/events"
	"google.golang.org/protobuf/proto"
)

func incoming() *events.Message {
	sender := types.NewJID("100", types.DefaultUserServer)
	return &events.Message{
		Info:    types.MessageInfo{MessageSource: types.MessageSource{Sender: sender, Chat: sender}, ID: "id1", Timestamp: time.Now()},
		Message: &waE2E.Message{Conversation: proto.String("hello")},
	}
}

func testInbox(t *testing.T) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite3", ":memory:")
	if err != nil {
		t.Fatal(err)
	}
	db.SetMaxOpenConns(1)
	t.Cleanup(func() { db.Close() })
	if err = initInbox(db); err != nil {
		t.Fatal(err)
	}
	return db
}

func TestIncoming(t *testing.T) {
	db := testInbox(t)
	add := func(e *events.Message) {
		if err := save(db, e, "Sam"); err != nil {
			t.Fatal(err)
		}
	}
	count := func(want int) {
		var n int
		if err := db.QueryRow("SELECT count(*) FROM messages").Scan(&n); err != nil || n != want {
			t.Fatal(err, n, want)
		}
	}
	e := incoming()
	add(e)
	add(e)
	count(1)
	e.Info.Chat = types.NewJID("123", types.GroupServer)
	e.Info.IsGroup = true
	e.Message = &waE2E.Message{ImageMessage: &waE2E.ImageMessage{Caption: proto.String("caption")}}
	add(e)
	count(2)
	check := func(want string) {
		var body string
		if err := db.QueryRow("SELECT body FROM messages WHERE kind='image'").Scan(&body); err != nil || body != want {
			t.Fatal(err, body)
		}
	}
	check("caption")
	change := &waE2E.ProtocolMessage{Key: &waCommon.MessageKey{ID: proto.String("id1")}, Type: waE2E.ProtocolMessage_MESSAGE_EDIT.Enum(), EditedMessage: &waE2E.Message{ImageMessage: &waE2E.ImageMessage{Caption: proto.String("corrected")}}}
	e.Message = &waE2E.Message{ProtocolMessage: change}
	add(e)
	check("corrected")
	change.Type = waE2E.ProtocolMessage_REVOKE.Enum()
	add(e)
	count(1)
	if _, err := db.Exec("UPDATE messages SET sent=0"); err != nil {
		t.Fatal(err)
	}
	if err := maintain(db, true); err != nil {
		t.Fatal(err)
	}
	count(0)
}

func TestExcluded(t *testing.T) {
	db := testInbox(t)
	for _, change := range []func(*events.Message){
		func(e *events.Message) { e.Info.IsFromMe = true },
		func(e *events.Message) { e.IsEphemeral = true },
		func(e *events.Message) { e.IsViewOnce = true },
		func(e *events.Message) { e.Info.Chat = types.StatusBroadcastJID },
		func(e *events.Message) { e.Info.Timestamp = time.Now().Add(-31 * 24 * time.Hour) },
		func(e *events.Message) {
			e.Message = &waE2E.Message{AudioMessage: &waE2E.AudioMessage{ViewOnce: proto.Bool(true)}}
		},
		func(e *events.Message) {
			e.Message = &waE2E.Message{ExtendedTextMessage: &waE2E.ExtendedTextMessage{ContextInfo: &waE2E.ContextInfo{Expiration: proto.Uint32(60)}, Text: proto.String("private")}}
		},
	} {
		e := incoming()
		change(e)
		if err := save(db, e, "Sam"); err != nil {
			t.Fatal(err)
		}
	}
	var n int
	if err := db.QueryRow("SELECT count(*) FROM messages").Scan(&n); err != nil || n != 0 {
		t.Fatal(err, n)
	}
}
