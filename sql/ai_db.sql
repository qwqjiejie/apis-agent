/*
 Navicat Premium Dump SQL

 Source Server         : 127.0.0.1-localhost
 Source Server Type    : MySQL
 Source Server Version : 80041 (8.0.41)
 Source Host           : localhost:3306
 Source Schema         : dodo

 Target Server Type    : MySQL
 Target Server Version : 80041 (8.0.41)
 File Encoding         : 65001

 Date: 08/03/2026 18:52:49
*/

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- ----------------------------
-- Table structure for ai_file_info
-- ----------------------------
DROP TABLE IF EXISTS `ai_file_info`;
CREATE TABLE `ai_file_info`  (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT 'Primary key ID',
  `file_id` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL COMMENT 'Unique file identifier',
  `file_name` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL COMMENT 'Original file name',
  `file_type` varchar(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'File type (pdf/doc/docx/txt/png/jpg, etc.)',
  `file_size` bigint NULL DEFAULT NULL COMMENT 'File size in bytes',
  `minio_path` varchar(1000) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'Storage path in MinIO',
  `extracted_text` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL COMMENT 'Extracted plain text content',
  `created_at` datetime NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'Creation time',
  `conversation_id` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'Optional conversation ID for association with a specific session',
  `status` varchar(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT 'PENDING' COMMENT 'File status: PENDING/PROCESSING/SUCCESS/FAILED',
  `update_time` datetime NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Update time',
  `embed` tinyint NULL DEFAULT NULL COMMENT 'Whether the file is vectorized',
  PRIMARY KEY (`id`) USING BTREE,
  UNIQUE INDEX `uk_file_id`(`file_id` ASC) USING BTREE,
  INDEX `idx_conversation_id`(`conversation_id` ASC) USING BTREE
) ENGINE = InnoDB AUTO_INCREMENT = 2029891708835364866 CHARACTER SET = utf8mb4 COLLATE = utf8mb4_general_ci COMMENT = 'File metadata table containing basic file information and extracted content' ROW_FORMAT = DYNAMIC;

-- ----------------------------
-- Table structure for ai_ppt_inst
-- ----------------------------
DROP TABLE IF EXISTS `ai_ppt_inst`;
CREATE TABLE `ai_ppt_inst`  (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT 'Instance ID',
  `conversation_id` varchar(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT 'Conversation ID',
  `template_code` varchar(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT 'Selected template code',
  `status` varchar(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT 'INIT' COMMENT 'Status',
  `query` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Original user request',
  `requirement` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Clarified requirements',
  `search_info` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Search information',
  `outline` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Outline',
  `ppt_schema` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'AI-generated presentation plan in JSON',
  `file_url` varchar(1000) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT 'Generated presentation file URL',
  `error_msg` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Failure reason',
  `create_time` datetime NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` datetime NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`) USING BTREE,
  INDEX `idx_conversation_id`(`conversation_id` ASC) USING BTREE,
  INDEX `idx_status`(`status` ASC) USING BTREE,
  INDEX `idx_template_code`(`template_code` ASC) USING BTREE
) ENGINE = InnoDB AUTO_INCREMENT = 2030251353580011522 CHARACTER SET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'AI presentation generation instance table' ROW_FORMAT = Dynamic;

-- ----------------------------
-- Table structure for ai_ppt_template
-- ----------------------------
DROP TABLE IF EXISTS `ai_ppt_template`;
CREATE TABLE `ai_ppt_template`  (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT 'Template ID',
  `template_code` varchar(50) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL COMMENT 'Unique template code',
  `template_name` varchar(100) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL COMMENT 'Template name',
  `template_desc` text CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL COMMENT 'Template description',
  `template_schema` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL COMMENT 'Template structure in JSON',
  `file_path` varchar(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NOT NULL COMMENT 'Presentation template file path',
  `style_tags` varchar(200) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT 'Style tags: technology, business, minimalist',
  `slide_count` int NULL DEFAULT NULL COMMENT 'Template slide count',
  `create_time` datetime NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`) USING BTREE,
  UNIQUE INDEX `template_code`(`template_code` ASC) USING BTREE,
  INDEX `idx_template_code`(`template_code` ASC) USING BTREE
) ENGINE = InnoDB AUTO_INCREMENT = 2 CHARACTER SET = utf8mb4 COLLATE = utf8mb4_0900_ai_ci COMMENT = 'AI presentation template table' ROW_FORMAT = Dynamic;

-- ----------------------------
-- Table structure for ai_session
-- ----------------------------
DROP TABLE IF EXISTS `ai_session`;
CREATE TABLE `ai_session`  (
  `id` bigint NOT NULL AUTO_INCREMENT COMMENT 'Primary key ID',
  `session_id` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NOT NULL COMMENT 'Session ID',
  `question` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL COMMENT 'User question',
  `answer` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL COMMENT 'AI response',
  `tools` varchar(1024) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'Names of invoked tools, comma-separated',
  `first_response_time` bigint NULL DEFAULT NULL COMMENT 'Time to first response in milliseconds',
  `total_response_time` bigint NULL DEFAULT NULL COMMENT 'Total response time in milliseconds',
  `create_time` datetime NULL DEFAULT CURRENT_TIMESTAMP COMMENT 'Creation time',
  `update_time` datetime NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT 'Update time',
  `reference` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL COMMENT 'Reference links',
  `agent_type` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'Agent type',
  `thinking` longtext CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL COMMENT 'Reasoning process',
  `fileid` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'File ID',
  `recommend` varchar(1000) CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci NULL DEFAULT NULL COMMENT 'Recommended questions',
  PRIMARY KEY (`id`) USING BTREE,
  INDEX `idx_session_id`(`session_id` ASC) USING BTREE COMMENT 'Session ID index',
  INDEX `idx_create_time`(`create_time` ASC) USING BTREE COMMENT 'Creation time index'
) ENGINE = InnoDB AUTO_INCREMENT = 2030594695312510979 CHARACTER SET = utf8mb4 COLLATE = utf8mb4_general_ci COMMENT = 'Conversation history between Agents and users with session isolation and memory support' ROW_FORMAT = DYNAMIC;

SET FOREIGN_KEY_CHECKS = 1;

INSERT INTO `ai_ppt_template` (`id`, `template_code`, `template_name`, `template_desc`, `template_schema`, `file_path`, `style_tags`, `slide_count`, `create_time`) VALUES (1, 'ai', 'AI科技风PPT', '适用于AI、人工智能、科技风等场景的PPT', '{\r\n  \"slides\": [\r\n    {\r\n      \"pageType\": \"COVER\",\r\n      \"pageDesc\": \"封面页\",\r\n      \"pageIndex\": 1,\r\n      \"data\": {\r\n        \"title\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"大标题\",\r\n          \"fontLimit\": 7\r\n        },\r\n        \"description\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"一句话描述\",\r\n          \"fontLimit\": 30         \r\n        },\r\n        \"author\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"作者姓名\",\r\n          \"fontLimit\": 10\r\n        }\r\n      }\r\n    },\r\n\r\n    {\r\n      \"pageType\": \"CATALOG\",\r\n      \"pageDesc\": \"目录页\",\r\n      \"pageIndex\": 2,\r\n      \"data\": {\r\n        \"catalog1\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"目录1\",\r\n          \"fontLimit\": 9\r\n        },\r\n        \"catalog2\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"目录2\",\r\n          \"fontLimit\": 9\r\n        },\r\n        \"catalog3\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"目录3\",\r\n          \"fontLimit\": 9\r\n        }\r\n      }\r\n    },\r\n\r\n    {\r\n      \"pageType\": \"COMPARE\",\r\n      \"pageDesc\": \"内容页，用于2者对比\",\r\n      \"pageIndex\": 3,\r\n      \"data\": {\r\n        \"title\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"大标题\",\r\n          \"fontLimit\": 9\r\n        },\r\n        \"content1\": {\r\n	      \"type\":\"text\",\r\n          \"content\": \"对比项1内容\",\r\n          \"fontLimit\": 60\r\n        },\r\n        \"content2\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"对比项2内容\",\r\n          \"fontLimit\": 60\r\n        }\r\n      }\r\n    },\r\n\r\n    {\r\n      \"pageType\": \"CONTENT\",\r\n      \"pageDesc\": \"内容页\",\r\n      \"pageIndex\": 4,\r\n      \"data\": {\r\n        \"title\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"大标题\",\r\n          \"fontLimit\": 9\r\n        },\r\n        \"subTitle\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"子标题\",\r\n          \"fontLimit\": 4\r\n        },\r\n        \"content\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"内容描述\",\r\n          \"fontLimit\": 55\r\n        },\r\n        \"image\": {\r\n		  \"type\":\"image\",\r\n          \"content\": \"根据需求生成配图\",\r\n          \"url\": \"图片URL地址\"\r\n        }\r\n      }\r\n    },\r\n\r\n    {\r\n      \"pageType\": \"END\",\r\n      \"pageDesc\": \"结束页\",\r\n      \"pageIndex\": 5,\r\n      \"data\": {\r\n        \"title\": {\r\n		  \"type\":\"text\",\r\n          \"content\": \"结束页大标题\",\r\n          \"fontLimit\": 5\r\n        }\r\n      }\r\n    }\r\n  ]\r\n}', 'C:\\Users\\Lenovo\\Desktop\\ppt-template\\ai.pptx', '科技、AI、人工智能', 5, '2026-02-23 14:53:15');
