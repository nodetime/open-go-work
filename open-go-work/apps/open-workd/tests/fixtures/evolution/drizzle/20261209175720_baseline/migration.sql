CREATE TABLE `child` (
	`id` integer PRIMARY KEY,
	`parent_id` integer NOT NULL,
	`note` text NOT NULL,
	CONSTRAINT `fk_child_parent_id_parent_id_fk` FOREIGN KEY (`parent_id`) REFERENCES `parent`(`id`)
);
--> statement-breakpoint
CREATE TABLE `parent` (
	`id` integer PRIMARY KEY,
	`name` text NOT NULL,
	`legacy` text
);
--> statement-breakpoint
CREATE TABLE `schema_meta` (
	`key` text PRIMARY KEY,
	`value` text NOT NULL
);
