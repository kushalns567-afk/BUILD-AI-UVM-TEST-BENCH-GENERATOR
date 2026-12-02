`timescale 1ns/1ps

module alu_pipelined #(
    parameter int WIDTH = 8
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             valid_in,
    input  logic [2:0]       op,
    input  logic [WIDTH-1:0] a,
    input  logic [WIDTH-1:0] b,
    output logic [WIDTH-1:0] result,
    output logic             carry,
    output logic             zero,
    output logic             valid_out
);
    logic [WIDTH:0] sum_ext;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            result    <= '0;
            carry     <= 1'b0;
            zero      <= 1'b1;
            valid_out <= 1'b0;
        end else begin
            valid_out <= valid_in;
            if (valid_in) begin
                case (op)
                    3'd0: begin // ADD
                        sum_ext = {1'b0, a} + {1'b0, b};
                        result <= sum_ext[WIDTH-1:0];
                        carry  <= sum_ext[WIDTH];
                        zero   <= (sum_ext[WIDTH-1:0] == '0);
                    end
                    3'd1: begin // SUB
                        sum_ext = {1'b0, a} - {1'b0, b};
                        result <= sum_ext[WIDTH-1:0];
                        carry  <= (a < b);
                        zero   <= (sum_ext[WIDTH-1:0] == '0);
                    end
                    3'd2: begin // AND
                        result <= a & b;
                        carry  <= 1'b0;
                        zero   <= ((a & b) == '0);
                    end
                    3'd3: begin // OR
                        result <= a | b;
                        carry  <= 1'b0;
                        zero   <= ((a | b) == '0);
                    end
                    3'd4: begin // XOR
                        result <= a ^ b;
                        carry  <= 1'b0;
                        zero   <= ((a ^ b) == '0);
                    end
                    3'd5: begin // SHL
                        result <= a << 1;
                        carry  <= a[WIDTH-1];
                        zero   <= ((a << 1) == '0);
                    end
                    3'd6: begin // SHR
                        result <= a >> 1;
                        carry  <= a[0];
                        zero   <= ((a >> 1) == '0);
                    end
                    default: begin // PASS A
                        result <= a;
                        carry  <= 1'b0;
                        zero   <= (a == '0);
                    end
                endcase
            end
        end
    end
endmodule
