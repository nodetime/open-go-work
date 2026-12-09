PRAGMA foreign_keys=OFF;--> statement-breakpoint
CREATE TABLE `__new_parent` (
	`id` integer PRIMARY KEY,
	`name` text NOT NULL,
	`nickname` text DEFAULT '' NOT NULL
);
--> statement-breakpoint
INSERT INTO `__new_parent`(`id`, `name`, `nickname`) SELECT `id`, `name`, `nickname` FROM `parent`;--> statement-breakpoint
DROP TABLE `parent`;--> statement-breakpoint
ALTER TABLE `__new_parent` RENAME TO `parent`;--> statement-breakpoint
PRAGMA foreign_keys=ON;