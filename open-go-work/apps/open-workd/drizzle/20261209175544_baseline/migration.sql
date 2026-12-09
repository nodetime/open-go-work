CREATE TABLE `assessment` (
	`id` integer PRIMARY KEY AUTOINCREMENT,
	`checked_at` text NOT NULL,
	`verdict` text NOT NULL,
	`items_json` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `audit_log` (
	`id` integer PRIMARY KEY AUTOINCREMENT,
	`at` text NOT NULL,
	`action` text NOT NULL,
	`detail_json` text NOT NULL,
	`reported` integer DEFAULT 0 NOT NULL
);
--> statement-breakpoint
CREATE TABLE `command_receipt` (
	`request_id` text PRIMARY KEY,
	`method` text NOT NULL,
	`result_json` text NOT NULL,
	`created_at` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `deployment` (
	`id` integer PRIMARY KEY AUTOINCREMENT,
	`project` text NOT NULL,
	`revision` text NOT NULL,
	`image_ref` text NOT NULL,
	`compose_hash` text NOT NULL,
	`state` text NOT NULL,
	`started_at` text NOT NULL,
	`finished_at` text,
	`result_json` text
);
--> statement-breakpoint
CREATE TABLE `kv` (
	`key` text PRIMARY KEY,
	`value` text NOT NULL,
	`updated_at` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `schema_meta` (
	`key` text PRIMARY KEY,
	`value` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `stream_cursor` (
	`channel` text PRIMARY KEY,
	`acked_seq` integer DEFAULT 0 NOT NULL,
	`state` text NOT NULL,
	`ended_at` text,
	`updated_at` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `stream_index` (
	`channel` text NOT NULL,
	`seq` integer NOT NULL,
	`segment` text NOT NULL,
	`offset` integer NOT NULL,
	`length` integer NOT NULL,
	`ts` integer NOT NULL,
	`kind` text,
	CONSTRAINT `stream_index_pk` PRIMARY KEY(`channel`, `seq`)
);
--> statement-breakpoint
CREATE TABLE `upgrade_history` (
	`id` integer PRIMARY KEY AUTOINCREMENT,
	`from_version` text NOT NULL,
	`to_version` text NOT NULL,
	`state` text NOT NULL,
	`reason` text,
	`at` text NOT NULL
);
